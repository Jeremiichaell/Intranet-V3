# Parche 19.1.0

Se instala sobre el 19.0.9. **No hay tablas nuevas ni SQL.** Son 2 archivos.

## Asistencia de supervisores sin home programado (Liderazgo y administración)
- Quien **no tiene home programado es presencial**: su asistencia sale del **checador**. Antes, si se conectaba en el modo operativo, esa conexión sustituía su entrada del checador y la ficha decía «Entrada Home / Salida Home · sigue conectado» (origen Plataforma) y le daba asistencia por la conexión.
- Ahora, sin home programado, la conexión **solo marca conexión**. Cuenta como bloque Home únicamente si queda claramente fuera de su turno del checador (por ejemplo checó de 9 a 18 y trabaja home de 19 a 21). Sin checada, esa conexión no le da asistencia.
- Con home programado (día, por horas o jornada extemporánea en home) todo sigue igual.
- Se calcula al leer, así que **corrige también los días anteriores** sin tocar datos.
- La regla de retardo no cambia: entrada hasta el minuto 11 del horario = asistencia (09:11 con horario 09:00 es asistencia; 09:12 ya es retardo).

## Archivos (2)
- `app/routers/checadas.py`
- `tests/test_parche_19_1_0.py` (nuevo)

## Marcha atrás
Reponer del 19.0.9 `app/routers/checadas.py` y borrar `tests/test_parche_19_1_0.py`.
