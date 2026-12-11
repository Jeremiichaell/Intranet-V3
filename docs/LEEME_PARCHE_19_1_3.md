# Parche 19.1.3

Se instala sobre el 19.1.2. **No hay tablas nuevas ni SQL.** Son 3 archivos.

## Guardias de fin de semana: tipo y horario en «Mi récord» del agente
- Al tocar un día de guardia en «Mi récord», el detalle decía solo «Guardia de fin de semana». Ahora dice **«Guardia home office»** o **«Guardia presencial»** y, si el supervisor le programó horario, agrega **«· Horario programado 09:00 a 15:00»**.
- El horario sale del que se captura al marcar la guardia (G o GP) en el dash. Si la guardia no tiene horario, no se muestra ninguno.
- Es solo lectura: no cambia cómo se mide la guardia (asistencia, retardo, falta).

## Archivos (3)
- `app/asistencia/registro.py`
- `app/frontend/auxiliares.html`
- `tests/test_parche_19_1_3.py` (nuevo)

## Marcha atrás
Reponer del 19.1.2 `registro.py` y `auxiliares.html`, y borrar `tests/test_parche_19_1_3.py`.
