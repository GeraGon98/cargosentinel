# Política de materiales peligrosos

Aplica a productos con clase de riesgo `hazardous`, como el API industrial (SKU-API-05).

## Documentación obligatoria

Todo embarque con materiales peligrosos viaja con la declaración IMDG firmada, la hoja de
datos de seguridad (SDS) en español e inglés y el número ONU de cada producto. Sin esos tres
documentos el embarque no sale del puerto de origen.

## Puertos y transportistas autorizados

Solo Atlantic Cargo (ATL) tiene certificación para carga peligrosa en su contrato. Los puertos
autorizados para recibirla son Port of Rotterdam (NLRTM), Port of Hamburg (DEHAM) y Port of
Jebel Ali (AEDXB). Port of Houston (USHOU) los recibe solo en la terminal especializada, con
48 horas de aviso.

## Desvíos

Un embarque con materiales peligrosos nunca se desvía a un puerto que no esté en la lista de
puertos autorizados, aunque sea la alternativa más cercana. Si no existe un puerto autorizado
viable, el embarque espera fondeado y se escala a nivel N3.

## Incidentes

Cualquier derrame, fuga o daño de empaque de carga peligrosa se registra como incidente de
tipo `damage` con severidad `critical` y se escala de inmediato al gerente de operaciones.
