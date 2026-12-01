"""Herramientas de solo lectura para indagar la operación más allá de un embarque.

Las descripciones le dicen al modelo cuándo usar cada una y cómo encadenarlas: las
respuestas traen referencias (`ORD-`, `SHP-`, `CUS-`, `SKU-`) para el siguiente paso.
"""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from cargosentinel.contracts.shipments import ShipmentStatus
from cargosentinel.contracts.tools import ToolSpec, tool_error
from cargosentinel.repositories import operations as repo

SessionFactory = Callable[[], Session]


class GetOrderArgs(BaseModel):
    reference: str = Field(pattern=r"^ORD-\d{4}$", description="Referencia, p. ej. ORD-1001")


class LookupArgs(BaseModel):
    query: str = Field(min_length=2, max_length=80, description="Código exacto o parte del nombre")


class SearchShipmentsArgs(BaseModel):
    destination: str | None = Field(
        default=None, description="Código (USLGB), nombre parcial (Long Beach) o país (US)"
    )
    origin: str | None = Field(default=None, description="Código, nombre parcial o país")
    status: ShipmentStatus | None = None
    carrier: str | None = Field(default=None, description="Código o nombre del transportista")
    customer: str | None = Field(default=None, description="Código (CUS-001) o nombre parcial")
    include_closed: bool = Field(
        default=False, description="true para incluir entregados y cancelados"
    )
    limit: int = Field(default=10, ge=1, le=25)


class ListOrdersArgs(BaseModel):
    status: str | None = Field(
        default=None, max_length=30, description="Estado exacto: pending, allocated, completed..."
    )
    customer: str | None = Field(default=None, description="Código (CUS-001) o nombre parcial")
    include_closed: bool = Field(
        default=False, description="true para incluir completadas y canceladas"
    )
    only_late: bool = Field(default=False, description="Solo las que llegan tarde")
    only_at_risk: bool = Field(default=False, description="Solo con alerta externa o retraso")
    limit: int = Field(default=10, ge=1, le=25)


class ListArgs(BaseModel):
    limit: int = Field(default=25, ge=1, le=25)


class ListProductsArgs(ListArgs):
    category: str | None = Field(
        default=None, max_length=40, description="pharma, electronics, food, medical..."
    )


class NoArgs(BaseModel):
    pass


def _page(rows: list[BaseModel], total: int, empty: str) -> dict:
    return {**_list_result(rows, empty), "total": total}


def _lookup_result(result, kind: str, query: str) -> dict:
    if result is None:
        return tool_error(f"No encontré {kind} que coincida con {query!r}", "not_found")
    if isinstance(result, repo.Ambiguous):
        return {
            "ambiguous": True,
            "message": f"Varios {kind}s coinciden con {query!r}; pide al usuario que elija.",
            "candidates": [c.model_dump() for c in result.candidates],
        }
    return result.model_dump(mode="json")


def _list_result(rows: list[BaseModel], empty: str) -> dict:
    return {
        "count": len(rows),
        "results": [row.model_dump(mode="json") for row in rows],
        **({"message": empty} if not rows else {}),
    }


def build_operations_tools(session_factory: SessionFactory) -> list[ToolSpec]:
    def get_order(args: GetOrderArgs) -> dict:
        with session_factory() as session:
            detail = repo.get_order_detail(session, args.reference)
        if detail is None:
            return tool_error(f"No existe la orden {args.reference}", "not_found")
        return detail.model_dump(mode="json")

    def get_customer(args: LookupArgs) -> dict:
        with session_factory() as session:
            return _lookup_result(
                repo.get_customer_detail(session, args.query), "cliente", args.query
            )

    def get_product(args: LookupArgs) -> dict:
        with session_factory() as session:
            return _lookup_result(
                repo.get_product_detail(session, args.query), "producto", args.query
            )

    def search_shipments(args: SearchShipmentsArgs) -> dict:
        with session_factory() as session:
            rows = repo.search_shipments(
                session,
                destination=args.destination,
                origin=args.origin,
                status=args.status,
                carrier=args.carrier,
                customer=args.customer,
                only_active=not args.include_closed and args.status is None,
                limit=args.limit,
            )
        return _list_result(rows, "Ningún embarque coincide con esos filtros.")

    def get_operations_overview(_: NoArgs) -> dict:
        with session_factory() as session:
            return repo.get_operations_overview(session).model_dump(mode="json")

    def list_orders(args: ListOrdersArgs) -> dict:
        with session_factory() as session:
            rows, total = repo.list_orders(
                session,
                status=args.status,
                customer=args.customer,
                include_closed=args.include_closed,
                only_late=args.only_late,
                only_at_risk=args.only_at_risk,
                limit=args.limit,
            )
        return _page(rows, total, "Ninguna orden coincide con esos filtros.")

    def list_customers(args: ListArgs) -> dict:
        with session_factory() as session:
            rows, total = repo.list_customers(session, limit=args.limit)
        return _page(rows, total, "No hay clientes registrados.")

    def list_products(args: ListProductsArgs) -> dict:
        with session_factory() as session:
            rows, total = repo.list_products(session, category=args.category, limit=args.limit)
        return _page(rows, total, "Ningún producto coincide con esos filtros.")

    return [
        ToolSpec(
            name="get_operations_overview",
            description=(
                "Foto general de la operación: órdenes por estado, valor abierto, órdenes "
                "en riesgo o tarde, embarques por estado y alertas vigentes por severidad. "
                "Úsala primero ante preguntas abiertas como '¿cómo va la operación?'."
            ),
            args_model=NoArgs,
            handler=get_operations_overview,
        ),
        ToolSpec(
            name="list_orders",
            description=(
                "Lista órdenes (por defecto abiertas) por fecha prometida, con cliente, "
                "valor, embarques y si están en riesgo o tarde. Filtra por estado, cliente, "
                "solo tarde o solo en riesgo. `total` indica cuántas cumplen los filtros."
            ),
            args_model=ListOrdersArgs,
            handler=list_orders,
        ),
        ToolSpec(
            name="list_customers",
            description=(
                "Lista clientes con nivel de servicio, órdenes abiertas, valor abierto, "
                "órdenes en riesgo y embarques activos con alertas."
            ),
            args_model=ListArgs,
            handler=list_customers,
        ),
        ToolSpec(
            name="list_products",
            description=(
                "Catálogo de productos con clase de riesgo, unidades sin asignar, en "
                "embarques activos y expuestas a alertas. Filtra por categoría."
            ),
            args_model=ListProductsArgs,
            handler=list_products,
        ),
        ToolSpec(
            name="get_order",
            description=(
                "Flujo completo de una orden (ORD-0000): cliente, líneas con cantidades "
                "pedidas/asignadas/pendientes, embarques que la transportan, embarques que "
                "llegarían después de la fecha prometida, alertas externas vigentes y línea "
                "de tiempo (creación, salidas, llegadas, fecha prometida)."
            ),
            args_model=GetOrderArgs,
            handler=get_order,
        ),
        ToolSpec(
            name="get_customer",
            description=(
                "Perfil operativo de un cliente por código (CUS-000) o nombre: nivel de "
                "servicio, órdenes por estado, órdenes abiertas con valor y si están en "
                "riesgo, embarques activos y cuáles tienen alertas. Si hay varios candidatos, "
                "devuelve la lista para que el usuario elija."
            ),
            args_model=LookupArgs,
            handler=get_customer,
        ),
        ToolSpec(
            name="get_product",
            description=(
                "Detalle de un producto por SKU o nombre: clase de riesgo, unidades sin "
                "asignar en órdenes abiertas, unidades en embarques activos y cuántas están "
                "expuestas a alertas, clientes y órdenes que lo piden."
            ),
            args_model=LookupArgs,
            handler=get_product,
        ),
        ToolSpec(
            name="search_shipments",
            description=(
                "Lista embarques por destino, origen, estado, transportista o cliente. Úsala "
                "para preguntas como '¿qué va hacia Long Beach?' o 'embarques de Hospital "
                "Central'. Por defecto solo activos (planned, in_transit, delayed)."
            ),
            args_model=SearchShipmentsArgs,
            handler=search_shipments,
        ),
    ]
