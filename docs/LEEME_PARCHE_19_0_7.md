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

## 4 · Janet: su parte operativa funciona como la de un ejecutivo IR
**Solo aplica a IR · Mesa de Control / Mesa de Facturación** (campaña cuyo nombre trae «Mesa de Facturación», «Mesa de Control» o «Ingersoll»). Los supervisores de las demás campañas ven el modo operativo general, y sus ejecutivos conservan su lista de pendientes por zona.
- En `/operativo`, Janet (supervisora de una campaña con trazabilidad de facturas) en «Registrar actividad» conserva los dos tipos. **Operativa** ya no pide hora ni número a mano: aparece **«Trabajar una factura»** (mismo codificador que un ejecutivo, para cubrir a alguien que falte): busca la factura (empieza a correr el tiempo), elige **estatus**, **tipo de contacto** y escribe el **comentario**; al guardar queda en su récord como actividad Operativa y en la bitácora de facturas con su nombre.
- **La hora de inicio y fin se calculan solas** (inicio = cuando buscó la factura, fin = al guardar). Si la factura no existe puede marcarla como nueva, igual que un ejecutivo.
- La actividad **Administrativa** sigue igual (con sus horas).
- **«Descargar mi bitácora»** (récord de actividades): Excel con todas sus actividades día por día (tipo, factura o actividad, estatus, contacto, inicio, fin, minutos, comentario). Disponible para todos los perfiles del modo operativo.
- Los demás supervisores no cambian.
- **Todos ven todo (solo en la Mesa de IR):** la lista de pendientes de cada ejecutivo de IR ya no se filtra por zona ni por ejecutivo; ven las pendientes de cualquiera (y la búsqueda ya era libre). Cambia `app/routers/facturas.py`.

## 5 · Alta de personal con turno de madrugada
- Al dar de alta (o editar el horario de) una persona de una campaña nueva, ya se acepta un turno como **22:00 a 06:00**: si la salida es menor que la entrada, se entiende que es **al día siguiente**. La jornada se calcula bien (8 h) y la comida puede caer después de la medianoche.
- Solo se acepta si el turno dura 12 h o menos; algo como 18:00 a 09:00 sigue marcando error por posible captura equivocada. Misma hora de entrada y salida sigue siendo error.
- Cambia `app/campanas/validar.py`.

## 6 · Número de empleado de hasta 12 dígitos
- El No. de empleado acepta de **3 a 12 dígitos** (antes 3 a 7) en altas, edición y la carga por Excel (campañas nuevas, Liderazgo y alta de campaña). Cambia `app/campanas/validar.py`, `app/campanas/plantilla.py`, `app/bitacora/validar.py` y `app/frontend/dashboard.html`.
- Ojo: es el mismo número del checador; el biométrico debe aceptar ese PIN.

## 7 · El contador del supervisor arranca al abrir el dash
- Al abrir el dash, el supervisor (y Dirección) queda **conectado solo**, entre o no al modo operativo: el contador empieza desde ahí. Si hoy ya cerró su jornada no se reabre. En home con foto y ubicación sigue pidiéndolas como antes.
- Quien ya checó en el biométrico (en sitio) **puede conectarse aunque no tenga home programado** (antes salía «sin conexión» y no dejaba).
- Al cerrar sesión se registra la salida también para Dirección.
- Cambian `app/routers/operativo.py`, `app/frontend/dashboard.html` y `tests/test_parche_19_0_6.py`.

## Marcha atrás
Reponer `app/campanas/validar.py`, `app/campanas/plantilla.py`, `app/bitacora/validar.py`, `app/routers/asistencia.py` y `app/routers/facturas.py` (del 19.0.6), borrar `app/asistencia/extemporaneo.py` y `app/operativo/facturas.py`, reponer `app/facturas/motor.py` y `app/operativo/store.py` y reponer `app/routers/operativo.py`, `app/routers/checadas.py`, `app/frontend/operativo.html`, `app/frontend/dashboard.html` y `tests/test_parche_19_0_6.py` del 19.0.6.

## Archivos
`app/routers/operativo.py`, `app/routers/checadas.py`, `app/frontend/operativo.html`, `app/frontend/dashboard.html`, `tests/test_parche_19_0_6.py`.
Nuevos: `app/asistencia/extemporaneo.py`, `app/operativo/facturas.py`, `tests/test_parche_19_0_7.py`. Además cambian `app/campanas/validar.py`, `app/campanas/plantilla.py`, `app/bitacora/validar.py`, `app/routers/asistencia.py`, `app/routers/facturas.py`, `app/facturas/motor.py` y `app/operativo/store.py`.
