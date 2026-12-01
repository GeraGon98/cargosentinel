"""Tools de riesgo con los tres niveles: lectura, generación de reportes y mutación propuesta.

- `get_shipments_at_risk` (read): cruza alertas externas, retrasos e incidentes abiertos.
- `generate_delay_report` (generate): escribe un CSV en `reports/` y devuelve su hash.
- `propose_reroute` (mutate): se prevalida contra el estado actual y solo produce
  `pending_approval`; su handler nunca corre desde `execute_tool`.
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from cargosentinel.contracts.events import SEVERITY_ORDER, Severity
from cargosentinel.contracts.operations import ShipmentOverview
from cargosentinel.contracts.operations_tools import (
    GenerateDelayReportArgs,
    GetShipmentsAtRiskArgs,
    ProposeRerouteArgs,
    ReportResult,
    ShipmentAtRisk,
    ShipmentsAtRiskResult,
)
from cargosentinel.contracts.shipments import ACTIVE_STATUSES
from cargosentinel.contracts.tools import ToolSpec, tool_error
from cargosentinel.repositories import incidents as incidents_repo
from cargosentinel.repositories import operations as operations_repo

SessionFactory = Callable[[], Session]
REPORTS_DIR = Path("reports")
DELAY_SEVERITY: Severity = "medium"
REPORT_COLUMNS = ("shipments", "references", "cargo_value_usd", "with_alerts", "open_incidents")


def _rank(severity: Severity) -> int:
    return SEVERITY_ORDER.index(severity)


def _assess(
    overview: ShipmentOverview,
    incidents: list[incidents_repo.OpenIncident],
    threshold: int,
) -> ShipmentAtRisk | None:
    reasons, levels = [], []
    alerts = [a.severity for a in overview.alerts if _rank(a.severity) >= threshold]
    if alerts:
        reasons.append("external_alert")
        levels.extend(alerts)
    if overview.shipment.status == "delayed" and _rank(DELAY_SEVERITY) >= threshold:
        reasons.append("delay")
        levels.append(DELAY_SEVERITY)
    severe = [i.severity for i in incidents if _rank(i.severity) >= threshold]
    if severe:
        reasons.append("open_incident")
        levels.extend(severe)
    if not reasons:
        return None
    return ShipmentAtRisk(
        reference=overview.shipment.reference,
        destination=overview.shipment.destination,
        eta=overview.shipment.estimated_arrival_at,
        risk_level=max(levels, key=_rank),
        reasons=reasons,
        cargo_value_usd=overview.cargo_value_usd,
    )


def _group_keys(overview: ShipmentOverview, group_by: str) -> list[str]:
    if group_by == "carrier":
        return [overview.shipment.carrier]
    if group_by == "destination":
        return [overview.shipment.destination]
    return overview.customers or ["sin cliente"]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def build_risk_action_tools(
    session_factory: SessionFactory,
    *,
    reports_dir: Path = REPORTS_DIR,
    clock: Callable[[], datetime] = _utcnow,
) -> list[ToolSpec]:
    def get_shipments_at_risk(args: GetShipmentsAtRiskArgs) -> dict:
        threshold = _rank(args.min_severity)
        with session_factory() as session:
            overviews = operations_repo.search_shipments(
                session, destination=args.destination, limit=1_000, now=clock()
            )
            incidents = (
                incidents_repo.open_incidents_by_shipment(
                    session, [o.shipment.reference for o in overviews]
                )
                if args.include_incidents
                else {}
            )
        items = [
            item
            for o in overviews
            if (item := _assess(o, incidents.get(o.shipment.reference, []), threshold))
        ]
        items.sort(key=lambda i: (-_rank(i.risk_level), -i.cargo_value_usd, i.reference))
        page = items[: args.limit]
        return ShipmentsAtRiskResult(count=len(page), items=page).model_dump(mode="json")

    def generate_delay_report(args: GenerateDelayReportArgs) -> dict:
        now = clock()
        since = now - timedelta(days=args.since_days)
        with session_factory() as session:
            overviews = operations_repo.search_shipments(session, limit=10_000, now=now)
            incidents = incidents_repo.open_incidents_by_shipment(
                session, [o.shipment.reference for o in overviews]
            )

        groups: dict[str, list[ShipmentOverview]] = defaultdict(list)
        for overview in overviews:
            eta = overview.shipment.estimated_arrival_at
            delayed = overview.shipment.status == "delayed" or any(
                i.type == "delay" for i in incidents.get(overview.shipment.reference, [])
            )
            if delayed and (eta is None or eta >= since):
                for key in _group_keys(overview, args.group_by):
                    groups[key].append(overview)

        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow((args.group_by, *REPORT_COLUMNS))
        for key in sorted(groups):
            rows = groups[key]
            references = sorted(o.shipment.reference for o in rows)
            writer.writerow(
                (
                    key,
                    len(rows),
                    " ".join(references),
                    round(sum(o.cargo_value_usd for o in rows), 2),
                    sum(1 for o in rows if o.alerts),
                    sum(len(incidents.get(ref, [])) for ref in references),
                )
            )
        content = buffer.getvalue().encode("utf-8")
        digest = hashlib.sha256(content).hexdigest()
        reports_dir.mkdir(parents=True, exist_ok=True)
        path = reports_dir / f"delay_report_{now:%Y%m%dT%H%M%SZ}_{digest[:8]}.csv"
        path.write_bytes(content)
        return ReportResult(
            report_id=f"RPT-{digest[:12]}",
            path=path.as_posix(),
            rows=len(groups),
            sha256=digest,
            generated_at=now,
        ).model_dump(mode="json")

    def check_reroute(args: ProposeRerouteArgs) -> dict | None:
        with session_factory() as session:
            routing = incidents_repo.get_shipment_routing(session, args.shipment_reference)
            destination_known = incidents_repo.location_exists(session, args.new_destination_code)
        if routing is None:
            return tool_error(f"No existe el embarque {args.shipment_reference}", "not_found")
        if routing.status not in ACTIVE_STATUSES:
            return tool_error(
                f"El embarque {routing.reference} está {routing.status}; no se puede redirigir.",
                "conflict",
            )
        if not destination_known:
            return tool_error(f"No existe el destino {args.new_destination_code}", "not_found")
        if routing.destination_code == args.new_destination_code:
            return tool_error(
                f"{routing.reference} ya tiene destino {routing.destination_code}.", "conflict"
            )
        return None

    def propose_reroute(_: ProposeRerouteArgs) -> dict:
        raise RuntimeError("Las mutaciones se ejecutan solo desde el flujo de aprobación.")

    return [
        ToolSpec(
            name="get_shipments_at_risk",
            description=(
                "Embarques activos en riesgo y por qué: alerta externa vigente (clima, "
                "sismos), estado delayed o incidente operativo abierto. Ordenados por "
                "severidad y valor de la carga. Úsala para '¿qué está en riesgo hoy?'."
            ),
            args_model=GetShipmentsAtRiskArgs,
            handler=get_shipments_at_risk,
        ),
        ToolSpec(
            name="generate_delay_report",
            description=(
                "Genera un reporte CSV de embarques retrasados (estado delayed o incidente "
                "de retraso abierto) agrupado por transportista, destino o cliente. Devuelve "
                "la ruta del archivo, el número de filas y su sha256."
            ),
            args_model=GenerateDelayReportArgs,
            handler=generate_delay_report,
            risk="generate",
        ),
        ToolSpec(
            name="propose_reroute",
            description=(
                "Propone redirigir un embarque activo a otro puerto (UN/LOCODE). No ejecuta "
                "nada: devuelve pending_approval para que un supervisor lo apruebe."
            ),
            args_model=ProposeRerouteArgs,
            handler=propose_reroute,
            risk="mutate",
            preflight=check_reroute,
        ),
    ]
