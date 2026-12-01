# Runbook: aviso de huracán

Procedimiento cuando el National Weather Service (NWS) emite un aviso o alerta de huracán
cerca de un puerto de destino de la operación.

## Detección

La ingesta de NWS vincula el aviso con los embarques activos cuyo destino está dentro del
radio configurado (por defecto 100 km). El puerto más expuesto de la red es Port of Houston
(USHOU), en la costa del Golfo de México.

## Primeras 2 horas

1. Confirmar el aviso en la fuente oficial y su vigencia.
2. Listar los embarques afectados con su carga, clientes y nivel de servicio.
3. Identificar carga `perishable` y clientes `critical`; esos embarques se atienden primero.
4. Escalar a N2; si hay clientes `critical` o carga peligrosa, a N3.

## Opciones de mitigación

- Esperar fondeado fuera de la zona del huracán: es la opción por defecto si el cierre
  esperado es menor a 48 horas y no hay carga `perishable`.
- Desviar a un puerto alterno: ver el runbook de cierre de puerto para la tabla de puertos
  alternos. Para Port of Houston, el alterno es Port of Long Beach (USLGB) con traslado
  terrestre, que agrega de 6 a 9 días.
- Adelantar la notificación a clientes según su nivel de servicio.

## Después del huracán

El puerto reabre por etapas. Hay que esperar el aviso de la autoridad portuaria y asumir 24
horas adicionales de congestión por cada día de cierre.
