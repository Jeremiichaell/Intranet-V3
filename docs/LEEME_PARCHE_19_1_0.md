# Parche 19.1.0

Se instala sobre el 19.0.9. **No hay tablas nuevas ni SQL.** Son 8 archivos.

## Asistencia de supervisores sin home programado (Liderazgo y administración)
- Quien **no tiene home programado es presencial**: su asistencia sale del **checador**. Antes, si se conectaba en el modo operativo, esa conexión sustituía su entrada del checador y la ficha decía «Entrada Home / Salida Home · sigue conectado» (origen Plataforma) y le daba asistencia por la conexión.
- Ahora, sin home programado, la conexión **solo marca conexión**. Cuenta como bloque Home únicamente si queda claramente fuera de su turno del checador (por ejemplo checó de 9 a 18 y trabaja home de 19 a 21). Sin checada, esa conexión no le da asistencia.
- Con home programado (día, por horas o jornada extemporánea en home) todo sigue igual.
- Se calcula al leer, así que **corrige también los días anteriores** sin tocar datos.

## Retardo desde el minuto 11
- Nueva regla (Dirección): entrada hasta el minuto **10** después de la hora programada = asistencia; **desde el minuto 11 = retardo**. Con horario 09:00: 09:10 es asistencia, 09:11 ya es retardo. Antes el límite era el minuto 11.
- Aplica a todas las campañas y a todo lo que mide retardo: dash (códigos A/R, ficha, semana), asistencia del agente («Mi récord»), turnos que cruzan la medianoche y la guardia con horario extemporáneo. Es un cambio de cifra: se calcula al leer, así que **recalcula también los días anteriores**; quien entró justo a los 11 minutos pasa de A a R.
- Textos actualizados en dash y en Auxiliares («Entrar hasta 10 minutos tarde cuenta como asistencia»).
- No toca el aviso por correo de guardias «se conectó tarde» (`GUARDIA_RETARDO_MIN`, sigue en 11).

## Estatus de Intercos y Complementos en la vista del agente
- Al elegir un estatus de Intercos o de Complementos (ej. «Complemento enviado»), el botón volvía a decir «Elige el estatus…» y pedía elegirlo otra vez, aunque ya estaba elegido. El estatus se guardaba en un selector oculto que solo traía el catálogo general de Facturas; ahora se agrega la opción si falta. Aplica en Auxiliares (agente) y en el modo operativo (supervisor).

## Archivos (8)
- `app/routers/checadas.py`
- `app/asistencia/registro.py`
- `app/asistencia/parser.py`
- `app/frontend/dashboard.html`
- `app/frontend/auxiliares.html`
- `app/frontend/operativo.html`
- `tests/test_parche_19_1_0.py` (nuevo)
- `tests/test_parche_18_24.py` y `tests/test_parche_19_0_8.py` (se actualizan al minuto 10)

## Marcha atrás
Reponer del 19.0.9 los archivos de arriba (borrar `tests/test_parche_19_1_0.py`).
