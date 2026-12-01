# Runbook: sismo cerca de un puerto

Procedimiento cuando USGS reporta un sismo cerca de un puerto de la red.

## Umbral

Se actúa cuando el sismo tiene magnitud 6.0 o mayor a menos de 300 km de un puerto con
embarques activos. Entre magnitud 5.0 y 5.9 solo se registra y se monitorea. Port of Long
Beach (USLGB) es el puerto de la red con mayor exposición sísmica.

## Acciones

1. Consultar con la autoridad portuaria si hay daños en grúas, muelles o accesos terrestres.
2. Suspender las salidas desde ese puerto hasta tener la confirmación de inspección.
3. Si el puerto queda cerrado más de 24 horas, aplicar el runbook de cierre de puerto.
4. Registrar un incidente de tipo `weather` para cada embarque con llegada en las siguientes
   72 horas.

## Réplicas

Durante las 48 horas posteriores, una réplica de magnitud 5.5 o mayor reinicia la inspección.
