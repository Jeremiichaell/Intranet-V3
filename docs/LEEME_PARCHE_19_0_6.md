# Parche 19.0.6 · Modo operativo de supervisores (primera parte)

Se instala **encima del 19.0.5**. Copiar `app/` y `tests/` sobre `backend/` y reiniciar el servicio. No crea tablas ni pide SQL: guarda en `operativo_supervisores.json` dentro de la carpeta de datos de Asistencia (`ASISTENCIA_DATA_DIR`).

## Resumen de cambios
1. **Modo operativo de supervisores:** interruptor Supervisión / Modo operativo centrado en el dash y pantalla `/operativo` (Conectado, registrar actividad Operativa o Administrativa, Récord de actividades). El supervisor no quita actividades; solo Dirección.
2. **Home programado por Dirección** (botón en Liderazgo → Asistencia y opción en la celda del día): todo el día o por horas; sin home programado no se conecta (Dirección entra siempre).
3. **Foto y ubicación** al conectarse y al salir (también al abrir el dash y al cerrar sesión con home programado); no se piden si ya checó en el biométrico ese día.
4. **Asistencia, home + site el mismo día, para supervisores y agentes:** se muestran por separado y se suman; lo que pase de 8 h laboradas (1 h de comida) es extra por autorizar y aparece en la lista de extras. Si el home quedó abierto y luego checa en site, el home termina en esa checada.
5. **Ficha del día más limpia:** Horario programado, Entrada Site, Entrada Home, Horas laboradas, Extra, Evidencia y Origen (sin «Registrada por» ni actividades del home).
6. **Asistencia, ajustes de uso:** incidencias en orden alfabético, cuadros de edición fijos que bloquean el scroll de fondo, desplegables que no se cierran al hacer scroll.
7. **Historial de cargas para el supervisor de la campaña** (Janet en Mesa de Facturación): ve el de las campañas donde es supervisor y desde ahí carga los trackers y layouts: **MY (Monterrey), MI, DF (MYDF), Intercos y Complementos** («Cargar» y «Cargar tracker» por zona, y «Cargar Intercos» / «Cargar Complementos», cada uno con su plantilla).
8. **Cargas de facturas incrementales** (Janet): lo ya cargado se conserva; basta subir lo nuevo y lo que cambió, sin repetir el histórico desde enero.

## 1 · Interruptor «Supervisión / Modo operativo»
- En el dash, **centrado en el encabezado**, los **Supervisores y Dirección** ven el interruptor «Supervisión / Modo operativo» (cristal, mismo tamaño en el dash y en `/operativo`). Se puede pasar de uno al otro sin cerrar la jornada.

## 2 · Pantalla de modo operativo (`/operativo`)
- Mismo diseño que la pantalla de Auxiliares del agente, pero sin comida, personal ni demás auxiliares: el estado es solo **Conectado** (con su cronómetro) y se cierra con «Registrar mi salida».
- Pestaña **Operativo**: el estado Conectado con su cronómetro y, al lado, **Registrar actividad** con solo dos tipos:
  - **Operativa:** número(s) de factura o folio (obligatorio; si son varios, separados por coma; cada número cuenta una sola vez).
  - **Administrativa:** qué actividad realizó (obligatorio; sugerencias: presentación, reporte, gestión de equipo, tareas administrativas, otro).
  - En ambas: **hora de inicio y de fin** y **comentario obligatorio**. No puede empezar en el futuro ni terminar antes de empezar.
- Pestaña **Récord de actividades**: la lista de todo lo que hizo mientras estuvo conectado (con su tipo, horas y comentario, y la opción de quitar) y los totales de horas operativas, administrativas y en total.
- Cada quien ve y registra solo lo suyo. Un agente no entra.

## 3 · Home programado de supervisores y cumplimiento (solo Dirección programa)
- En la misma pantalla `/operativo`, **Dirección** ve el panel «Home de supervisores»: elige uno o varios supervisores, un rango de fechas (hasta 31 días, de hoy en adelante) y si es **home todo el día** (horario abierto) o **horas en home** (inicio y fin, antes o después de la jornada presencial). Repetir lo mismo no duplica; «Quitar» borra un día.
- El supervisor ve en su pantalla «Home programado: 20:00–22:00», su resultado del día y sus próximos días.
- **Cumplimiento del día** (se puede ver cualquier fecha): por supervisor, lo programado, sus conexiones, las horas dentro de lo programado (y las de fuera), el resultado y sus actividades. Resultados: Pendiente, En curso, **Cumplió**, **Más de lo programado**, **Menos de lo programado**, **No se conectó** y Sin programar.
- Se guarda en el mismo archivo `operativo_supervisores.json`. Todavía no es obligatorio estar programado para conectarse.

## 4 · El home del supervisor llega a la tabla de Asistencia
- En **Liderazgo y administración → Asistencia** (y en la campaña donde esté el supervisor), el día en que se conectó en el modo operativo aparece como **jornada Home**: entrada = su primera conexión, salida = la última (sin salida si sigue conectado) y horas = la suma de sus conexiones.
- Si ese día también checó en el biométrico y los horarios **no se traslapan** (por ejemplo presencial de 09:00 a 18:00 y home de 20:00 a 22:00, o al revés: home de 07:00 a 09:00 y luego presencial), el detalle del día muestra los dos bloques, **Entrada Site** y **Entrada Home**, y las horas del día son la suma de los dos. Si se traslapan, manda el registro Home, como con los agentes.
- En el detalle del día se ven **Entrada Site** y **Entrada Home** por separado; las actividades del home viven en el modo operativo (no se repiten en la ficha).
- El home solo no cuenta como hora extra ni hay que autorizarlo (es parte de su jornada); sí cuenta cuando se suma a una jornada presencial (ver abajo). La persona se reconoce por su correo contra el personal de Liderazgo y administración, así que debe estar dada de alta con correo.

- **Horas extra:** si ese mismo día el supervisor tiene jornada presencial (checador) y además home, lo que pase de 8 h laboradas (con 1 h de comida) es hora extra y queda «por autorizar». Ejemplo: checador 9:00–18:00 + home 19:00–21:00 = +2:00 h extra.

## 5 · Programar el home desde la tabla de Asistencia, y exigirlo para conectarse
- En **Liderazgo y administración → Asistencia**, el botón **«Home office programado»** (vuelve a la barra, solo en esa vista; en las campañas de agentes sigue como estaba) ahora programa el home de los supervisores con su propio modo: **todo el día** (horario abierto) o **por horas** (inicio y fin, antes o después de la jornada presencial). Se eligen los supervisores, las fechas y «Programar» o «Quitar»; la lista de próximos días muestra las horas. Solo Dirección programa (el supervisor recibe un aviso). El nombre se enlaza con el acceso de Supervisor por nombre; si no coincide, avisa a quién no encontró.
- **También desde la celda de un día:** en Liderazgo y administración, al dar clic en un día de hoy en adelante, «Cambiar incidencia» trae **«Home office (programar)»** (todo el día o por horas, hasta una fecha, o a todo el equipo) y **«Quitar home programado»**.
- Los desplegables del dash ya no se cierran al llegar al final de su lista y seguir con el scroll.
- **Regla:** un supervisor solo se conecta en el modo operativo si Dirección le programó home ese día; si no, la pantalla dice «No tienes home programado hoy…» y el botón Conectarme no se habilita. **Dirección entra siempre.** `OPERATIVO_HOME_PROGRAMADO=0` la apaga (cualquiera se conecta).
- El panel de `/operativo` sigue funcionando igual y programa lo mismo.

## 6 · Foto y ubicación al conectarse y al salir
- Al pulsar **Conectarme** o **Registrar mi salida**, la pantalla abre la cámara frontal y pide la ubicación; solo se continúa con «Tomar foto y continuar». Si se niega el permiso o se cancela, no se registra nada.
- Dirección ve en la tabla de supervisores un 📍 (mapa) y un 📷 (foto) junto a cada entrada y salida. La foto solo la sirve el sistema a Dirección (`/api/operativo/foto`); se guarda en `operativo_fotos/` dentro de la carpeta de datos de Asistencia.
- **Desde el dash:** si el supervisor tiene home programado hoy y abre el dash sin estar conectado, el dash le pide foto y ubicación (no se puede omitir; solo «Cerrar sesión») y queda conectada su jornada. Al pulsar **Cerrar sesión** estando conectado, vuelve a pedirlas y registra la salida; si cancela, sigue con la sesión abierta. Ya no hace falta entrar al modo operativo para eso.
- **Si el supervisor ya pasó por el checador biométrico ese día (presencial), no se le pide foto ni ubicación** al conectarse ni al salir; la pantalla lo avisa. La foto solo aplica al home de verdad.
- `OPERATIVO_EVIDENCIA=0` apaga la regla (se conecta sin foto ni ubicación). Por omisión está encendida. Requiere https (o localhost) para la cámara.

## Cómo probar
1. `pytest tests/`: debe pasar todo.
2. Entrar como Supervisor: el interruptor aparece junto al logo. Pulsar el icono del ticket, «Conectarme», registrar una actividad operativa (con número) y una administrativa (con descripción) y verlas en «Récord de actividades». Recargar: se conserva.
3. Conectarme pide cámara y ubicación; en el reporte de Dirección aparecen 📍 y 📷.
4. Sin comentario o con la hora de fin antes de la de inicio, la pantalla avisa y no guarda.

## Marcha atrás
Reponer `app/main.py`, `app/frontend/dashboard.html`, `app/routers/checadas.py`, `app/routers/bitacora.py`, `tests/conftest.py`, `tests/test_bitacora.py` y `tests/test_modalidad.py` del 19.0.5 y borrar `app/operativo/`, `app/routers/operativo.py` y `app/frontend/operativo.html`.

## Archivos
Nuevos: `app/operativo/__init__.py`, `app/operativo/store.py`, `app/routers/operativo.py`, `app/frontend/operativo.html`, `tests/test_parche_19_0_6.py`. Modificados: `app/main.py`, `app/frontend/dashboard.html`, `app/routers/checadas.py`, `app/routers/bitacora.py`, `tests/conftest.py`, `tests/test_bitacora.py`, `tests/test_modalidad.py`.


## Home + site el mismo día (supervisores y agentes)
- La ficha del día se simplificó: Horario programado, Entrada Site, Entrada Home, Horas laboradas (horas en site + horas en home − 1 h de comida), Extra y Origen (se quitó «Registrada por», que repetía a Origen).
- Aplica igual a agentes: jornada en site + home adicional el mismo día; lo que pasa de 8 h laboradas (1 h de comida) es extra por autorizar (también aparece en la lista de extras).
- Si el home quedó abierto (se fue la luz, no pulsó Salir) y después checa en el site, el home termina en esa checada y el checador cuenta aparte; se suman. Si los horarios se traslapan, sigue siendo el mismo turno (el home sustituye al checador).
- Archivos nuevos en el parche: `app/routers/checadas.py`, `tests/test_modalidad.py`.

## Historial de cargas para el supervisor de la campaña (Janet en Mesa de Facturación)
- El enlace ya se mostraba desde el 19.0.5, pero el servidor solo mandaba el historial a Jeremy y a Janet le llegaba vacío. Ahora un **Supervisor** ve el Historial de cargas **solo de las campañas dadas de alta donde es supervisor** (por correo o nombre en el layout). Lo de Conekta y las demás campañas sigue siendo de Jeremy; Dirección que no es Jeremy y los agentes siguen sin verlo.
- En su Historial de cargas de Mesa de Facturación Janet puede **cargar los trackers de MY (Monterrey), MI y DF, y los layouts de Intercos y Complementos** (probado con un supervisor de una campaña de facturación). Requiere que figure como supervisora de la campaña en el layout.
- Deshacer una carga sigue igual: cualquiera solo la suya; Jeremy, cualquiera.
- Archivos: `app/routers/bitacora.py`, `tests/test_bitacora.py`.

## Cargas de facturas: solo lo nuevo y lo que cambió (Janet)
- Las cargas de Mesa de Facturación (zonas DF, MY, MI con su tracker, Intercos y Complementos) **ya son incrementales**: lo cargado se queda guardado y **no hace falta subir todos los días desde enero**. Se puede subir solo lo nuevo y lo que cambió.
  - Factura nueva: entra con la fecha de esa carga.
  - Factura que ya estaba y trae **otro estatus**: se actualiza con un movimiento nuevo (fecha y hora de esa carga, a nombre de quien la trabajó) y conserva todo su historial; si estaba abierta de julio y llega «OK» el 9 de diciembre, se cierra con esa fecha.
  - Factura que ya estaba con el mismo estatus: no cambia. Facturas que **no vienen en el archivo**: no se tocan ni se borran.
- No hubo cambio de lógica; se agregó una prueba con este caso y una línea en la pantalla de cargas que lo explica.
