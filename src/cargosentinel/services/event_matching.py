"""Join explícito evento externo -> embarque, por cercanía al destino de la ruta.

Es una regla determinista y medible: el LLM recibe el vínculo ya resuelto. Si el vínculo
lo decidiera el modelo, no podríamos medir su precisión ni explicar un falso positivo.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

from cargosentinel.contracts.events import ExternalEventInput
from cargosentinel.contracts.risk import EventShipmentMatch
from cargosentinel.contracts.shipments import ACTIVE_STATUSES, ShipmentSummary

DEFAULT_RADIUS_KM = 100.0
EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def find_affected_shipments(
    event: ExternalEventInput,
    shipments: Iterable[ShipmentSummary],
    radius_km: float = DEFAULT_RADIUS_KM,
) -> list[EventShipmentMatch]:
    """Embarques activos cuyo destino está a `radius_km` o menos del evento.

    `confidence_score` decae linealmente con la distancia: 1.0 en el epicentro y 0.0 en
    el borde del radio. Ordenados del más cercano al más lejano.
    """
    matches = []
    for shipment in shipments:
        destination = shipment.destination
        if shipment.status not in ACTIVE_STATUSES:
            continue
        if destination.latitude is None or destination.longitude is None:
            continue
        distance = haversine_km(
            event.latitude, event.longitude, destination.latitude, destination.longitude
        )
        if distance > radius_km:
            continue
        matches.append(
            EventShipmentMatch(
                shipment=shipment,
                match_method="location_rule",
                distance_km=round(distance, 1),
                confidence_score=round(1 - distance / radius_km, 3),
                rationale=(
                    f"El destino {destination.code} ({destination.name}) está a "
                    f"{distance:.1f} km del evento, dentro del radio de {radius_km:.0f} km."
                ),
            )
        )
    return sorted(matches, key=lambda m: m.distance_km)
