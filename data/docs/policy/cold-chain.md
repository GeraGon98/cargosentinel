# Política de cadena de frío

Aplica a todo producto con clase de riesgo `perishable` que requiera temperatura controlada,
en particular las vacunas refrigeradas (SKU-VAC-01) y el café de especialidad (SKU-CAF-01).

## Rango de temperatura

Las vacunas refrigeradas se transportan entre 2 °C y 8 °C en contenedor refrigerado (reefer).
El café de especialidad no requiere refrigeración, pero no debe superar 30 °C ni 70 % de
humedad relativa. Una excursión de temperatura es cualquier lectura fuera del rango durante
más de 30 minutos continuos.

## Tiempo máximo de demora

Un embarque con vacunas no puede acumular más de 72 horas de demora sobre su ETA original sin
una evaluación de calidad. Al llegar a 48 horas de demora, el operador debe abrir un incidente
de tipo `delay` con severidad `high` y avisar al supervisor de transporte.

Si la demora supera 72 horas, el lote queda en cuarentena hasta que el área de calidad revise
los registros del data logger. Nunca se entrega al cliente un lote en cuarentena.

## Registro y evidencia

Cada contenedor reefer lleva un data logger con lecturas cada 15 minutos. El transportista
debe entregar el archivo de lecturas dentro de las 24 horas posteriores a la llegada. Sin ese
archivo, el lote se trata como si hubiera tenido una excursión de temperatura.

## Desvíos con carga refrigerada

Antes de proponer un desvío de un embarque con carga `perishable`, el operador confirma que el
puerto alterno tenga conexiones eléctricas para reefers y que el tiempo adicional no rebase el
límite de 72 horas. Solo Pacific Freight (PCF) y Oceanic Lines (OCN) tienen contenedores reefer
certificados en su contrato; Atlantic Cargo (ATL) no transporta carga refrigerada.

## Clientes de salud

Clínica Delta (CUS-002) y Hospital Central (CUS-006) reciben vacunas e insumos médicos. Una
excursión de temperatura en sus embarques se notifica en menos de 2 horas, conforme al nivel
de servicio `critical`.
