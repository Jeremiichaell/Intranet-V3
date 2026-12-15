# Parche 19.1.4

Se instala sobre el 19.1.3. **No hay tablas nuevas ni SQL.** Son 5 archivos.

## 1. Home office de un agente: puede ser retardo
- Antes, todo día de home office de un agente (su conexión en el dash) salía **siempre como asistencia**, aunque se hubiera conectado tarde. Caso: a Mariana se le programó home a última hora, se conectó (con foto y ubicación) pasada su hora de entrada y quedó **A** en vez de **R**.
- Ahora el home de un agente se mide contra su horario igual que el presencial: entrada hasta el minuto 10 = asistencia; desde el minuto 11 = retardo (si ese día tiene jornada extemporánea, se mide contra la suya). La ficha también muestra los minutos de retardo.
- **No cambia:** la guardia de fin de semana (sigue sin retardo) y la conexión de supervisores en el modo operativo (sigue contando como asistencia).
- Se calcula al leer: **recalcula también los días anteriores**. Quien se conectó tarde en home y salía A pasará a R (si ya lo corrigieron a mano, se queda como lo puso el supervisor).

## 2. Cuando se cambia una incidencia a mano, la ficha lo dice
- Al poner a mano **asistencia** o **retardo** (AM / RM) el sistema guarda **quién** lo hizo (el nombre de su sesión; si no trae nombre, su correo). La ficha lo muestra con **nombre y primer apellido** (las dos primeras palabras), por ejemplo «Jeremy Reséndiz» y **cuándo**.
- En la ficha del día (con su hora de entrada y salida, como siempre, y los botones «Cambiar incidencia» y «Salida anticipada») aparecen dos líneas nuevas: **«Incidencia cambiada: Cambiada a mano por X · 15/12 10:32»** y **«Según la checada: Retardo»** (o Asistencia), para ver de un vistazo qué decía el checador. El cuadro de edición de ese día también muestra quién y cuándo.
- Lo cambiado a mano **antes** de este parche no trae quién ni cuándo (ese dato no se guardaba): ahí la línea dirá «Cambiada a mano por el supervisor» y la comparación contra la checada.
- Si después se pone otra incidencia (descanso, falta…), el dato se limpia.

## Archivos (5)
- `app/asistencia/registro.py`
- `app/asistencia/store.py`
- `app/routers/asistencia.py`
- `app/frontend/dashboard.html`
- `tests/test_parche_19_1_4.py` (nuevo)

## Marcha atrás
Reponer del 19.1.3 `registro.py`, `store.py`, `routers/asistencia.py` y `dashboard.html`, y borrar `tests/test_parche_19_1_4.py`.
