# Parche 19.0.5 · Guardia en casa = Home office programado, corrección de incidencias para supervisores y pendientes oficiales de la bitácora

Se instala **encima del 19.0.4**. Copiar `app/` y `tests/` sobre `backend/` y reiniciar el servicio. No crea tablas. SQL opcional: `11_limpiar_capa_tickets.sql` (ver punto 3).

**Lo nuevo de esta revisión (además de los puntos de abajo):**
- Modo operativo de supervisores (interruptor Supervisión / Modo operativo, actividades Operativa y Administrativa, Récord).
- Home programado por Dirección (botón en Liderazgo → Asistencia y opción en la celda del día), con foto y ubicación al conectarse y al salir.
- Asistencia: home + site el mismo día se suman, con extra por autorizar (supervisores y agentes); ficha del día más limpia (Entrada Site, Entrada Home, Horas laboradas, Extra, Origen).
- Historial de cargas para Janet (trackers MY, MI, DF, Intercos y Complementos) y cargas incrementales (solo lo nuevo y lo que cambió).

## 1 · Guardia en casa ya deja entrar como Home office
- **Causa:** el candado de Home office (parche 18.28) solo miraba el «Home office programado» de Asistencia. Una guardia marcada en la cuadrícula (G) era otra cosa, así que quien tenía guardia en casa y no tenía además Home programado recibía «Hoy no tienes Home office programado» y no podía entrar.
- **Ahora:** una guardia **G (en casa)** del día cuenta como Home office programado, y sus próximos días aparecen en «Próximos». La guardia **GP (presencial)** no cuenta: esa es de oficina y se checa en el biométrico.
- No cambia nada más del candado: sin Home ni guardia, el agente sigue entrando como Site con su checada.

## 2 · El supervisor pide la corrección de SUS incidencias
- En **Liderazgo y administración → Asistencia**, el supervisor toca un día pasado (o de hoy) de **su propia fila** y elige lo que le corresponde (asistencia, falta justificada, incapacidad, descanso o «solo que lo revisen») con un motivo. No cambia nada por sí mismo.
- **La resuelve Dirección** (aprobar, corregir o rechazar) desde el mismo panel de avisos de siempre; aparece como «Liderazgo y administración · revisión de incidencia por resolver». El supervisor ve en el mismo día si está pendiente, aprobada o rechazada (con el motivo).
- Reglas iguales a las del agente: una por día, hasta 5 pendientes, solo últimos 45 días. Aviso por correo a Ramsés y a Jeremy en cada paso.
- Un supervisor solo pide por sí mismo; no puede pedir por otro ni resolver su propia solicitud.

## 3 · Los pendientes de Conekta son los de la bitácora
- **Causa de 227 contra 200:** los tickets cargados al dash (tablas `dash_lote` / `dash_fila`, módulo «tickets») pisaban por folio a los del Excel; folios que en la bitácora ya estaban Resueltos seguían En Espera en el dash.
- **Ahora:** la capa de tickets de Conekta se ignora y los tickets, y por tanto los Pendientes, salen solo de `Bitacora_Conekta_2026.xlsx`. KPIs, calidad, altas y retros cargados al dash **no cambian**.
  - El botón «Cargar» de Producción (Conekta) ya no existe y el servidor rechaza cualquier carga de «tickets» (410).
  - **Borrar lo ya guardado:** ejecutar `11_limpiar_capa_tickets.sql` (raíz del zip, PostgreSQL). Respalda en `dash_lote_tickets_resp` y `dash_fila_tickets_resp`, borra solo los tickets de Conekta y trae al final cómo deshacerlo. Hacer antes el respaldo normal de la base. Con la capa ignorada el SQL no es urgente: la cifra ya sale de la bitácora; el SQL solo limpia lo guardado.
  - Para regresar todo como estaba (capa y botón de carga): `BITACORA_TICKETS_DE_LA_BITACORA=0` y reiniciar.
- Después de instalar, Pendientes debe coincidir con «En Espera» de la bitácora que lee el servidor (con la de hoy: 199). Ojo: el servidor lee la copia de **SharePoint**; si esa es una versión vieja, la cifra será la de esa versión.

## 4 · Un mismo día presencial y remoto (y al revés)
- **Auxiliares:** quien trabajó en Site y se va (por ejemplo a las 18:00) puede conectarse después en **Home office** el mismo día (con foto y ubicación como siempre). El tramo de Site se cierra en su último latido. La inversa también: quien trabajó en Home y se corta (se fue la luz) puede entrar después a **Site** con su checada. Con una sesión de Home todavía abierta no se entra a Site: primero se finaliza.
- **Tabla de Asistencia:** al abrir el día de esa persona aparecen dos renglones, **Presencial (checador)** y **Remoto (Home office)**, cada uno con hora de entrada, hora de salida y horas. El día va de la primera entrada a la última salida y las horas son la **suma de los dos bloques** (el hueco entre uno y otro no cuenta; la comida de 1 h se resta una vez, como siempre).
- Si el horario del checador y el del registro Home se traslapan se trata como antes (el registro Home sustituye al checador), así no se duplican horas.
- Un solo registro Home por día: si trabaja Home, luego Site y quiere volver a Home ese mismo día, esa tercera conexión no se registra.

## 5 · El motor de alertas de Asistencia vive desde noviembre 2026
- Además de lo del 19.0.4 (Baja procedente, faltas y retardos de semana y mes, retros), ahora **también** cuentan solo desde el 1-nov-2026: las tarjetas de arriba de la tabla (Asistencia de la semana, Faltas injustificadas, Jornadas incompletas), la alerta «N días seguidos sin descanso» y las alertas críticas de la semana.
- Una semana de octubre sigue mostrando sus códigos en la cuadrícula (nada se borra), pero sin alertas y con las tarjetas en cero. La fecha vive en `window.ATT_CONTEO_DESDE` (`dashboard.html`).
- Horas extra y horas laboradas no cambian: ya están autorizadas o pagadas.

## 6 · Mesa de Facturación (Ingersoll Rand): los trackers viven en Historial de cargas, con zona Complementos
- El tracker de Mesa de control ya **no** está en Producción. Cada tarjeta de zona de Historial de cargas trae ahora tres botones: **Cargar** (diaria, «Sin acción»), **Cargar tracker** (con estatus) y **Plantilla**.
- Historial de cargas lo ve y lo usa cualquier supervisor (Janet incluida) o Dirección que tenga la campaña; el servidor ya aceptaba la carga del supervisor.
- Complementos e Intercos ya no son zonas: son **procesos** (sección 10). Las zonas siguen siendo DF, MY y MI.

## 7 · Facturas: nombre completo, pendientes de meses anteriores y bajas
- «Quién lo trabajó»: la plantilla (hoja Equipo) y las cargas usan nombre completo: **Janet Lara Cora** y el equipo como «Nombre Apellido Apellido». Si en un tracker viene «Janet», se guarda como Janet Lara Cora.
- Facturas pendientes de meses atrás: la fecha del lote ahora puede ser hasta 400 días atrás (antes 62). Una factura de diciembre que se envía en enero conserva su origen (diciembre) y su envío cuenta en enero. Si el tracker de enero trae una factura que ya estaba, no se duplica. En la ficha de facturas aparece el renglón «N son arrastre de meses anteriores (…)».
- Asistencia: una persona con baja deja de aparecer desde las semanas del mes siguiente a su baja (David Santa Rosa y Gael desaparecen de diciembre). Las semanas de noviembre y anteriores siguen mostrándola con su BAJA.

## 8 · Modo oscuro en la vista del agente
- En Auxiliares (vista del agente) con el equipo en modo oscuro, las filas de tickets y los botones «En espera de cliente», «Escalado» y «Cerrado» se veían con texto claro sobre fondo claro. Ahora tienen fondo oscuro translúcido, texto claro, borde visible y la barra de tiempo se distingue. También en modo oscuro se leen la captura de facturas (estatus, tipo de contacto, comentarios y el buscador) y los campos de captura de trabajo: antes llevaban letra clara sobre fondo blanco. Solo cambia `app/frontend/auxiliares.html`; el modo claro queda igual.

## 9 · Mesa de Facturación: Producción desde los trackers, estatus que resuelven, sin KPIs y buscador
- **Producción por ejecutivo:** sale de los trackers cargados (no de un layout de KPIs). Cada zona va con su ejecutivo: DF con Mario, MY con Edith y MI con Gabriela, salvo que el supervisor reparta otra cosa en la pestaña Facturas. Al sincronizar, las facturas ya cargadas sin ejecutivo (o con uno que no es de su zona y que nadie ha trabajado) pasan al de su zona; por eso antes solo aparecía Mario.
- **Estatus que resuelven una factura (solo estos 8):** Factura enviada, Factura enviada Portal, Fac aceptada en proceso de pago, Fac aceptada en proceso de pago (portal), Pagado, OK, OK refacturado y Factura de venta. Todos los demás quedan como pendientes. Aplica a lo ya cargado.
- **Sin pestaña de KPIs** en las campañas con trazabilidad de facturas (Ingersoll Rand): quedan Producción, Pendientes, Asistencia, Auxiliares, Equipo, Facturas e Historial de cargas.
- **Buscar una factura:** el cuadro conserva lo escrito y el resultado aunque la ficha se refresque, deja pegar, y además de la factura completa encuentra por número suelto (por ejemplo «0020053») o por folio, si solo hay una coincidencia. Si algo falla ahora avisa en pantalla.

## 10 · Mesa de Facturación: procesos Intercos y Complementos con «Quién lo trabajó»
- En Historial de cargas, debajo de las zonas, hay dos tarjetas de **proceso**: Intercos y Complementos, cada una con **Cargar** y **Plantilla**.
- **Layout de Intercos:** el de su Excel (hoja «Intercos»); el estatus es «Status Resguardo / Contabilidad» y la zona sale del prefijo de la factura (DF-, MY-, MI-). **Layout de Complementos:** el de la hoja «Base» (Serie, Número, Nombre Receptor, Status, MESA DE AYUDA); el complemento se identifica como «RR-28847». Si subes tu libro completo se lee la hoja del proceso.
- **Última columna «Quién lo trabajó»** (Gaby, Mario, Edith o Janet; «Gaby» se reconoce como Gabriela): la pieza entra a su nombre, viaja a Producción y a su perfil. Una pieza que ya estaba no se duplica: vale lo último que subes (estatus y responsable). Si falta la columna la carga avisa y las piezas entran sin responsable.
- **Qué resuelve:** en Intercos, los mismos 8 estatus de Facturas. En Complementos, «Enviado por correo» (cuenta como Factura enviada), «Correo y portal» y «Subido a portal» (Factura enviada Portal) y el «OK» de la Mesa de ayuda; el texto original queda en la nota. Lo demás queda pendiente.
- **Producción:** la campaña pasa a llevar tres procesos (Facturas, Intercos, Complementos): en «Facturas por proceso» suma lo de cada uno y quién lo trabajó, incluida Janet con su nombre. Las tarjetas de zona cuentan solo Facturas. El reparto automático por zona no pisa a quien el layout marcó.

## 11 · Reporte de Auxiliares: entrada y salida tal cual el checador
- En un día pasado, si el agente no tiene sesión en Auxiliares (por ejemplo una guardia en sábado), el reporte ya no sale vacío: toma **entrada y salida de Asistencia** (las que se ven en el dash) y lo avisa en Observación.
- Si el día sí tiene sesión, **«Última desconexión» es la salida del checador** cuando existe (en lugar de la última conexión de Auxiliares). El día en curso no cambia: sigue «Conectado al corte».
- **Todos los días en Auxiliares:** las flechas del selector de día y el botón «Ayer» ya no se saltan sábado y domingo; el reporte del mes incluye los sábados y domingos en que alguien registró auxiliares (los que nadie usó no se cuentan como falta).
- Solo cambia `app/frontend/dashboard.html`.

## 12 · Janet (y cualquier supervisor) ya ve Historial de cargas en Mesa de Facturación
- **Causa:** el enlace «Historial de cargas» del menú es uno solo para todas las campañas y el código lo escondía para todo el que no fuera Jeremy. Por eso Janet veía Producción, Pendientes, Asistencia, Auxiliares, Equipo y Facturas, pero no Historial.
- **Ahora:** cada campaña decide: en Mesa de Facturación y en las campañas con carga lo ve quien las trabaja (Janet incluida); en Conekta sigue siendo solo de Jeremy.

## Cómo probar
1. `pytest tests/`: debe pasar todo (en desarrollo: 683 pasan, 10 se omiten).
2. Programar una guardia en casa (G) para un sábado a un agente que no tenga Home programado: ese día entra como Home office sin error.
3. Pendientes de Conekta = «En Espera» de la bitácora.
4. Agente con checada de 09:00 a 18:00 que a las 20:00 se conecta en Home: en Auxiliares lo deja entrar; en la tabla de Asistencia su día muestra los dos bloques con sus horas.
5. Entrar como supervisor, Liderazgo y administración, tocar un día pasado propio y pedir la corrección. Entrar como Dirección: aparece en avisos; aprobarla deja el día en Asistencia.
6. Entrar como Janet a Mesa de Facturación → Historial de cargas: ver las zonas DF, MY y MI con sus tres botones y las tarjetas de proceso Intercos y Complementos; Producción ya no muestra el tracker.

## Marcha atrás
Reponer `app/bitacora/overlay.py`, `app/routers/bitacora.py`, `app/auxiliares/store.py`, `app/routers/checadas.py`, `app/routers/auxiliares.py`, `app/routers/vacaciones.py`, `app/notify/asistencia.py`, `app/facturas/motor.py`, `app/routers/facturas.py`, `app/routers/campanas.py`, `app/routers/produccion.py`, `app/frontend/dashboard.html` y `app/frontend/auxiliares.html` del 19.0.4. Las solicitudes ya guardadas (`lider.correcciones.json`) las ignora el 19.0.4.

## Archivos
Modificados: `app/bitacora/overlay.py`, `app/routers/bitacora.py`, `app/auxiliares/store.py`, `app/routers/checadas.py`, `app/routers/auxiliares.py`, `app/routers/vacaciones.py`, `app/notify/asistencia.py`, `app/facturas/motor.py`, `app/routers/facturas.py`, `app/routers/campanas.py`, `app/routers/produccion.py`, `app/frontend/dashboard.html`, `app/frontend/auxiliares.html`. Nuevo: `tests/test_parche_19_0_5.py`; cambian `tests/conftest.py`, `tests/test_facturas_motor.py` y `tests/test_parche_18_26.py`.

## Historial de cargas de Janet y cargas incrementales (revisión del 19.0.5)
- **Historial de cargas para el supervisor de la campaña** (Janet en Mesa de Facturación): el enlace ya se mostraba, pero el servidor solo mandaba el historial a Jeremy. Ahora un **Supervisor** ve el historial de las campañas dadas de alta donde es supervisor (por correo o nombre en el layout). Lo de Conekta y las demás campañas sigue siendo de Jeremy; Dirección que no es Jeremy y los agentes siguen sin verlo. Deshacer una carga no cambia (cada quien la suya; Jeremy, cualquiera). Requiere que Janet figure como supervisora de Mesa de Facturación en el layout.
- Desde ese Historial Janet carga los trackers de **MY (Monterrey), MI y DF** («Cargar» y «Cargar tracker» por zona) y los layouts de **Intercos y Complementos**.
- **Cargas incrementales:** lo ya cargado se conserva y **no hace falta subir todo desde enero**: basta subir lo nuevo y lo que cambió. Una factura que ya estaba y trae otro estatus recibe un movimiento nuevo (fecha y hora de esa carga, a nombre de quien la trabajó) y conserva su historial; con el mismo estatus no cambia; las que no vienen en el archivo no se tocan. Se agregó una línea en la pantalla de cargas que lo explica.
- Archivos de esta revisión: `app/routers/bitacora.py`, `app/frontend/dashboard.html`, `tests/test_bitacora.py`, `tests/test_parche_19_0_5.py`, `LEEME_PARCHE_19_0_5.md`.

---

## Parte 2 del 19.0.5 · Modo operativo de supervisores, home y asistencia

Va incluida en este mismo parche. Copiar `app/` y `tests/` sobre `backend/` y reiniciar el servicio. No crea tablas ni pide SQL: guarda en `operativo_supervisores.json` dentro de la carpeta de datos de Asistencia (`ASISTENCIA_DATA_DIR`).

## Resumen de cambios
1. **Modo operativo de supervisores:** interruptor Supervisión / Modo operativo centrado en el dash y pantalla `/operativo` (Conectado, registrar actividad Operativa o Administrativa, Récord de actividades). El supervisor no quita actividades; solo Dirección.
2. **Home programado por Dirección** (botón en Liderazgo → Asistencia y opción en la celda del día): todo el día o por horas; sin home programado no se conecta (Dirección entra siempre).
3. **Foto y ubicación** al conectarse y al salir (también al abrir el dash y al cerrar sesión con home programado); no se piden si ya checó en el biométrico ese día.
4. **Asistencia, home + site el mismo día, para supervisores y agentes:** se muestran por separado y se suman; lo que pase de 8 h laboradas (1 h de comida) es extra por autorizar y aparece en la lista de extras. Si el home quedó abierto y luego checa en site, el home termina en esa checada.
5. **Ficha del día más limpia:** Horario programado, Entrada Site, Entrada Home, Horas laboradas, Extra, Evidencia y Origen (sin «Registrada por» ni actividades del home).
6. **Asistencia, ajustes de uso:** incidencias en orden alfabético, cuadros de edición fijos que bloquean el scroll de fondo, desplegables que no se cierran al hacer scroll.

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
Para quitar solo esta parte, reponer `app/main.py`, `app/frontend/dashboard.html`, `app/routers/checadas.py`, `tests/conftest.py`, `tests/test_bitacora.py` y `tests/test_modalidad.py` del 19.0.5 y borrar `app/operativo/`, `app/routers/operativo.py` y `app/frontend/operativo.html`.

## Archivos
Nuevos: `app/operativo/__init__.py`, `app/operativo/store.py`, `app/routers/operativo.py`, `app/frontend/operativo.html`, `tests/test_parche_19_0_6.py`. Modificados: `app/main.py`, `app/frontend/dashboard.html`, `app/routers/checadas.py`, `tests/conftest.py`, `tests/test_modalidad.py`.


## Home + site el mismo día (supervisores y agentes)
- La ficha del día se simplificó: Horario programado, Entrada Site, Entrada Home, Horas laboradas (horas en site + horas en home − 1 h de comida), Extra y Origen (se quitó «Registrada por», que repetía a Origen).
- Aplica igual a agentes: jornada en site + home adicional el mismo día; lo que pasa de 8 h laboradas (1 h de comida) es extra por autorizar (también aparece en la lista de extras).
- Si el home quedó abierto (se fue la luz, no pulsó Salir) y después checa en el site, el home termina en esa checada y el checador cuenta aparte; se suman. Si los horarios se traslapan, sigue siendo el mismo turno (el home sustituye al checador).
- Archivos nuevos en el parche: `app/routers/checadas.py`, `tests/test_modalidad.py`.
