# Política de escalamiento

Tres niveles de atención para riesgos y incidentes de la operación.

## Niveles

- N1, operador de turno: monitorea alertas, abre incidentes y consulta embarques.
- N2, supervisor de transporte: aprueba desvíos de hasta 50,000 USD de valor de carga,
  aprueba notificaciones a clientes y coordina con los transportistas.
- N3, gerente de operaciones: aprueba desvíos de más de 50,000 USD, decisiones sobre carga
  peligrosa y cualquier acción que afecte a más de cinco embarques a la vez.

## Cuándo escalar

Se escala a N2 cuando un embarque activo tiene una alerta externa de severidad `high` o un
incidente abierto de severidad `high`. Se escala a N3 cuando la severidad es `critical`, cuando
hay carga peligrosa involucrada o cuando un cliente `critical` puede recibir tarde un pedido.

## Tiempos de respuesta interna

N2 debe responder en menos de 1 hora en horario laboral y en menos de 2 horas fuera de él.
N3 debe responder en menos de 4 horas. Si no hay respuesta, el operador escala al siguiente
nivel sin esperar más.
