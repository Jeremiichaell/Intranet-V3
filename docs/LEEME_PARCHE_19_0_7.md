# Parche 19.0.7 · Modo operativo de Dirección y horario extemporáneo de supervisores y agentes

Se instala **encima del 19.0.6**. Copiar `app/` y `tests/` sobre `backend/` y reiniciar el servicio. No crea tablas ni pide SQL.

## 1 · Modo operativo de Dirección: solo marca su conexión
- Dirección (Jeremy, Ramsés, Luis Luna, Arturo Jiménez y Alan Jiménez) entra a `/operativo` y solo ve **Conectado** y «Registrar mi salida»: se guarda su **hora de entrada y de salida**.
- **No registra actividades** (se oculta «Registrar actividad» y «Récord de actividades»; el servidor responde 403 si lo intentan) y **no se les pide foto ni ubicación**. Tampoco hay verificaciones aleatorias.
- Los supervisores siguen igual (home programado, foto y ubicación, actividades).

## 2 · Horario extemporáneo (supervisores fuera de su jornada habitual)
- En **Liderazgo y administración → Asistencia**, al dar clic en un día de hoy en adelante, «Cambiar incidencia» trae **«Horario extemporáneo (programar)»** (hora de inicio y fin, hasta una fecha, o a todo el equipo) y **«Quitar horario extemporáneo»**. Solo Dirección programa.
- Sirve para quien viene fuera de su horario (ej. Daniel entra a las 19:00), en sitio o en home. El supervisor ve «Horario extemporáneo: 19:00–22:00» en su pantalla.
- En el **detalle del día** aparece el horario extemporáneo y, si cae entre las 20:00 y las 06:00, la mención **«X h entre las 20:00 y las 06:00: se pagan como horas nocturnas»**. Es solo una mención: no cambia faltas, retardos ni extras.
- Se guarda en `operativo_supervisores.json` junto con el home programado.

## 3 · Horario extemporáneo también para agentes
- En **Asistencia** de cada campaña, el supervisor o Dirección da clic en un día de hoy en adelante → **«Horario extemporáneo (programar)»** / **«Quitar horario extemporáneo»** (inicio y fin, hasta una fecha, o todo el equipo).
- **Se puede programar el mismo día aunque ya tenga FI**: al programarlo se quita la falta injustificada de ese día (ej. son las 4:00 pm y se le programa 10:00 pm).
- El detalle del día muestra el horario y la mención de horas nocturnas (20:00–06:00). Se guarda en `<campaña>.ext.json` (con historial). Es solo mención: no cambia retardos ni extras.

## Marcha atrás
Reponer `app/routers/asistencia.py` (del 19.0.6), borrar `app/asistencia/extemporaneo.py` y reponer `app/routers/operativo.py`, `app/routers/checadas.py`, `app/frontend/operativo.html`, `app/frontend/dashboard.html` y `tests/test_parche_19_0_6.py` del 19.0.6.

## Archivos
`app/routers/operativo.py`, `app/routers/checadas.py`, `app/frontend/operativo.html`, `app/frontend/dashboard.html`, `tests/test_parche_19_0_6.py`.
Nuevos: `app/asistencia/extemporaneo.py`, `tests/test_parche_19_0_7.py`. Además cambia `app/routers/asistencia.py`.
