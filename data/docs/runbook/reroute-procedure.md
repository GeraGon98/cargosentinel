# Runbook: desvío de embarques

Pasos para proponer y aprobar el cambio de destino de un embarque.

## Propuesta

El operador o el asistente usan la herramienta `propose_reroute` con la referencia del
embarque (SHP-), el código del puerto alterno y el motivo. La herramienta prevalida que el
embarque esté activo y que el destino nuevo exista; si procede, devuelve `pending_approval`.

## Validaciones antes de aprobar

- El puerto alterno está en la tabla de puertos alternos del runbook de cierre de puerto.
- La carga peligrosa solo va a puertos autorizados para materiales peligrosos.
- La carga `perishable` no rebasa su límite de demora con el tiempo adicional.
- El transportista tiene servicio al puerto alterno o se contrata el traslado terrestre.

## Costos

Un desvío tiene un costo base de 1,800 USD por contenedor más el traslado terrestre, que se
estima en 2.5 USD por kilómetro. El costo lo absorbe la empresa salvo que el contrato del
transportista diga otra cosa.

## Aprobación

Aprueba N2 si el valor de la carga es de hasta 50,000 USD y N3 si es mayor. Al aprobarse, se
notifica a los clientes afectados según su nivel de servicio.
