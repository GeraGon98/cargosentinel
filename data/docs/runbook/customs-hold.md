# Runbook: retención aduanal

Procedimiento cuando la aduana retiene un embarque en el puerto de destino.

## Registro

Abrir un incidente de tipo `customs` con severidad `medium`. Si la carga es `perishable` o el
cliente es `critical`, la severidad es `high`.

## Documentos que se revisan

Factura comercial, lista de empaque, conocimiento de embarque (bill of lading) y, para carga
peligrosa, la declaración IMDG. La causa más común de retención es una diferencia entre la
cantidad declarada y la cantidad física.

## Plazos

El agente aduanal debe responder en menos de 8 horas. Si la retención supera 48 horas, se
escala a N2 y se avisa al cliente según su nivel de servicio. Los días de retención por error
documental de la empresa no son fuerza mayor y sí generan crédito al cliente.
