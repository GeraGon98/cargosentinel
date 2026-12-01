# Niveles de servicio a clientes

Cada cliente tiene un nivel de servicio (`service_tier`) que define plazos y compromisos.

## Nivel critical

Para clientes del sector salud, como Clínica Delta (CUS-002) y Hospital Central (CUS-006).
La ventana de entrega es la fecha prometida sin tolerancia. Monitoreo continuo de sus
embarques, aviso de riesgo en menos de 2 horas y escalamiento directo a N3 si la entrega puede
llegar tarde.

## Nivel priority

Para clientes como Norte Retail (CUS-001), TecnoSur Distribución (CUS-004) y Alimentos del
Pacífico (CUS-005). Tolerancia de 24 horas sobre la fecha prometida, aviso de riesgo en menos
de 12 horas y revisión diaria de sus órdenes abiertas.

## Nivel standard

Para clientes como Mercado Horizonte (CUS-003). Tolerancia de 72 horas sobre la fecha
prometida y aviso en menos de 24 horas.

## Prioridad ante recursos escasos

Si una disrupción obliga a elegir qué embarques desviar primero, el orden es: carga
`perishable` de clientes `critical`, después el resto de clientes `critical`, después
`priority` y al final `standard`. Dentro del mismo nivel, primero la carga de mayor valor.
