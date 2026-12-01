"""Modelos SQLAlchemy del esquema creado en `migrations/versions/0001_*`.

Las migraciones son la fuente de verdad del esquema; estos modelos deben reflejarlas.
`uv run alembic check` falla si alguno se desalinea.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CHAR,
    Boolean,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Dimensión fija de las columnas `vector`; cambiarla exige una migración nueva.
EMBED_DIM = 768


class Base(DeclarativeBase):
    pass


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _fk(target: str) -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey(target), nullable=False)


class Location(Base):
    __tablename__ = "locations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    country_code: Mapped[str] = mapped_column(CHAR(2))
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    created_at: Mapped[datetime] = _created_at()


class Carrier(Base):
    __tablename__ = "carriers"

    id: Mapped[uuid.UUID] = _uuid_pk()
    code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[uuid.UUID] = _uuid_pk()
    code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    service_tier: Mapped[str] = mapped_column(Text, server_default="standard")
    created_at: Mapped[datetime] = _created_at()


class Product(Base):
    __tablename__ = "products"

    id: Mapped[uuid.UUID] = _uuid_pk()
    sku: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    unit_weight_kg: Mapped[Decimal] = mapped_column(Numeric(10, 3))
    unit_value_usd: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    risk_class: Mapped[str] = mapped_column(Text, server_default="standard")
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = _created_at()


class Route(Base):
    __tablename__ = "routes"
    __table_args__ = (
        Index("idx_routes_origin_destination", "origin_location_id", "destination_location_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    origin_location_id: Mapped[uuid.UUID] = _fk("locations.id")
    destination_location_id: Mapped[uuid.UUID] = _fk("locations.id")
    carrier_id: Mapped[uuid.UUID] = _fk("carriers.id")
    mode: Mapped[str] = mapped_column(Text)
    expected_transit_hours: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = _created_at()

    origin: Mapped[Location] = relationship(foreign_keys=[origin_location_id])
    destination: Mapped[Location] = relationship(foreign_keys=[destination_location_id])
    carrier: Mapped[Carrier] = relationship()


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (Index("idx_orders_customer_status", "customer_id", "status"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    reference: Mapped[str] = mapped_column(Text, unique=True)
    customer_id: Mapped[uuid.UUID] = _fk("customers.id")
    status: Mapped[str] = mapped_column(Text, server_default="pending")
    promised_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _created_at()

    customer: Mapped[Customer] = relationship()


class Shipment(Base):
    __tablename__ = "shipments"
    __table_args__ = (Index("idx_shipments_route_status", "route_id", "status"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    reference: Mapped[str] = mapped_column(Text, unique=True)
    route_id: Mapped[uuid.UUID] = _fk("routes.id")
    status: Mapped[str] = mapped_column(Text, server_default="planned")
    departed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    estimated_arrival_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    actual_arrival_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _created_at()

    route: Mapped[Route] = relationship()
    allocations: Mapped[list[ShipmentAllocation]] = relationship(back_populates="shipment")
    incidents: Mapped[list[Incident]] = relationship(back_populates="shipment")


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        UniqueConstraint("order_id", "product_id"),
        Index("idx_order_items_product", "product_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    order_id: Mapped[uuid.UUID] = _fk("orders.id")
    product_id: Mapped[uuid.UUID] = _fk("products.id")
    quantity_ordered: Mapped[int] = mapped_column(Integer)
    unit_price_usd: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    created_at: Mapped[datetime] = _created_at()

    order: Mapped[Order] = relationship()
    product: Mapped[Product] = relationship()


class ShipmentAllocation(Base):
    __tablename__ = "shipment_allocations"
    __table_args__ = (
        UniqueConstraint("shipment_id", "order_item_id"),
        Index("idx_shipment_allocations_order_item", "order_item_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    shipment_id: Mapped[uuid.UUID] = _fk("shipments.id")
    order_item_id: Mapped[uuid.UUID] = _fk("order_items.id")
    quantity_shipped: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created_at()

    shipment: Mapped[Shipment] = relationship(back_populates="allocations")
    order_item: Mapped[OrderItem] = relationship()


class ExternalEvent(Base):
    __tablename__ = "external_events"
    __table_args__ = (UniqueConstraint("source", "source_event_id"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    source: Mapped[str] = mapped_column(Text)
    source_event_id: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    raw_payload: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    ingested_at: Mapped[datetime] = _created_at()

    links: Mapped[list[EventShipmentLink]] = relationship(back_populates="event")


Index("idx_external_events_occurred_at", ExternalEvent.occurred_at.desc())
Index("idx_external_events_expires_at", ExternalEvent.expires_at)


class EventShipmentLink(Base):
    __tablename__ = "event_shipment_links"
    __table_args__ = (
        UniqueConstraint("event_id", "shipment_id"),
        Index("idx_event_shipment_links_shipment_status", "shipment_id", "status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    event_id: Mapped[uuid.UUID] = _fk("external_events.id")
    shipment_id: Mapped[uuid.UUID] = _fk("shipments.id")
    match_method: Mapped[str] = mapped_column(Text)
    confidence_score: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    status: Mapped[str] = mapped_column(Text, server_default="candidate")
    rationale: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()

    event: Mapped[ExternalEvent] = relationship(back_populates="links")


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (Index("idx_incidents_shipment_status", "shipment_id", "status"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    reference: Mapped[str] = mapped_column(Text, unique=True)
    shipment_id: Mapped[uuid.UUID] = _fk("shipments.id")
    type: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="open")
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    description: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()

    shipment: Mapped[Shipment] = relationship(back_populates="incidents")


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index("idx_audit_log_event_type_occurred_at", "event_type", "occurred_at"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    category: Mapped[str] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


Index("idx_audit_log_occurred_at", AuditLog.occurred_at.desc())


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = _uuid_pk()
    code: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)
    doc_type: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(Text)
    embed_model: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _created_at()

    chunks: Mapped[list[Chunk]] = relationship(
        back_populates="document", cascade="all, delete-orphan", passive_deletes=True
    )


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (UniqueConstraint("document_id", "ordinal"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    section: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBED_DIM))
    tsv: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('spanish', coalesce(section, '') || ' ' || text)", persisted=True),
    )
    created_at: Mapped[datetime] = _created_at()

    document: Mapped[Document] = relationship(back_populates="chunks")


Index(
    "idx_chunks_embedding",
    Chunk.embedding,
    postgresql_using="hnsw",
    postgresql_ops={"embedding": "vector_cosine_ops"},
)
Index("idx_chunks_tsv", Chunk.tsv, postgresql_using="gin")


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    __table_args__ = (Index("idx_chat_sessions_actor", "actor"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    actor: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, server_default="")
    summarized_turns: Mapped[int] = mapped_column(Integer, server_default="0")
    consolidated_turns: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _created_at()

    turns: Mapped[list[ChatTurn]] = relationship(
        back_populates="session", order_by="ChatTurn.ordinal", passive_deletes=True
    )


class ChatTurn(Base):
    __tablename__ = "chat_turns"
    __table_args__ = (UniqueConstraint("session_id", "ordinal"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    session_id: Mapped[str] = mapped_column(
        Text, ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()

    session: Mapped[ChatSession] = relationship(back_populates="turns")


class Memory(Base):
    __tablename__ = "memories"
    __table_args__ = (Index("idx_memories_actor_expires_at", "actor", "expires_at"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    actor: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBED_DIM))
    embed_model: Mapped[str] = mapped_column(Text)
    session_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _created_at()
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
