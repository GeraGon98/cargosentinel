"""Herramienta de solo lectura `get_shipment`: estado, ruta y carga de un embarque."""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from cargosentinel.contracts.tools import ToolSpec, tool_error
from cargosentinel.repositories.events import list_events_for_shipment
from cargosentinel.repositories.shipments import get_shipment_by_reference


class GetShipmentArgs(BaseModel):
    reference: str = Field(pattern=r"^SHP-\d{4}$", description="Referencia, p. ej. SHP-0001")


def build_get_shipment_tool(session_factory: Callable[[], Session]) -> ToolSpec:
    def get_shipment(args: GetShipmentArgs) -> dict:
        with session_factory() as session:
            summary = get_shipment_by_reference(session, args.reference)
            if summary is None:
                return tool_error(f"No existe el embarque {args.reference}", "not_found")
            events = list_events_for_shipment(session, summary.shipment_id)
        return {
            **summary.model_dump(mode="json"),
            "total_value_usd": summary.total_value_usd,
            "customers": summary.customers,
            "external_events": [event.model_dump(mode="json") for event in events],
        }

    return ToolSpec(
        name="get_shipment",
        description=(
            "Detalle de un embarque por su referencia (SHP-0000): estado, ruta, llegada "
            "estimada, carga con su orden (ORD-) y cliente, y eventos externos vigentes "
            "(clima, sismos). Para buscar por destino o cliente usa search_shipments."
        ),
        args_model=GetShipmentArgs,
        handler=get_shipment,
    )
