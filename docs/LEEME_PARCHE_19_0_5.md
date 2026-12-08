# Parche 19.0.5 · Guardia en casa = Home office programado, corrección de incidencias para supervisores y pendientes oficiales de la bitácora

Se instala **encima del 19.0.4**. Copiar `app/` y `tests/` sobre `backend/` y reiniciar el servicio. No crea tablas. SQL opcional: `11_limpiar_capa_tickets.sql` (ver punto 3).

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
