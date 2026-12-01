# Política de aprobación de acciones

CargoSentinel propone acciones, pero nunca las ejecuta por su cuenta.

## Acciones que requieren aprobación

Toda acción que cambie el estado de la operación requiere aprobación humana explícita:
redirigir un embarque, notificar a un cliente, cerrar un incidente o cambiar una fecha
prometida. En el sistema, estas herramientas tienen nivel de riesgo `mutate` y solo devuelven
`pending_approval`.

## Quién aprueba

El aprobador depende del valor de la carga afectada: hasta 50,000 USD aprueba el supervisor de
transporte (N2); por encima de ese valor aprueba el gerente de operaciones (N3). Una misma
persona no puede proponer y aprobar la misma acción.

## Vigencia de una propuesta

Una propuesta pendiente vence a las 24 horas. Si la situación cambia, por ejemplo si se
levanta el aviso que motivó el desvío, la propuesta se descarta y se genera una nueva.

## Evidencia mínima

Cada propuesta incluye la alerta o incidente que la motiva, los embarques y clientes
afectados, el valor de la carga y el costo estimado de la alternativa.
