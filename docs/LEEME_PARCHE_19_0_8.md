# Parche 19.0.8 · «Regresar» en el panel de facturas (consulta sin tipificar)

Se instala **encima del 19.0.7**. Copiar `app/` y `tests/` sobre `backend/` y reiniciar el servicio. No crea tablas ni pide SQL.

## Qué resuelve
Al buscar una factura (ejecutivos de IR y Janet) quedaba «Trabajando» y **obligaba a tipificar** para salir, aunque solo estuvieran consultando.

## Qué cambia
- Nuevo botón **«Regresar»** (junto a «Guardar», y también cuando la factura no se encuentra): cierra la factura **sin pedir tipificación**. El ejecutivo vuelve a «En línea».
- Ese tiempo se guarda como **consulta**: mientras no haya una acción (tipificación), solo cuenta como consulta.
  - **Janet:** queda en su récord de actividades como Operativa con estatus «Consulta» (aparece en su bitácora descargable).
  - **Ejecutivos:** se guarda en la factura y sale en la bitácora de facturas, en una hoja nueva **«Consultas»** (quién, desde/hasta, factura, minutos).
- La factura **no recibe un movimiento nuevo**: su historial y su estatus no cambian. En la ficha se ve «N consultas sin tipificar (última de …)».
- Si alguien busca **otra factura** teniendo una abierta sin tipificar, la anterior queda como consulta (antes se perdía ese tiempo). Si vuelve a buscar la **misma**, el reloj sigue donde iba.

## Horario extemporáneo de madrugada
- Al programar un **horario extemporáneo** (supervisores en Liderazgo y agentes en Asistencia) ya se acepta uno que cruza la medianoche, por ejemplo **22:00 a 06:00**: si el fin es menor que el inicio, se toma como el **día siguiente**. Misma hora de inicio y fin sigue siendo error.
- Las **horas nocturnas** (20:00 a 06:00) se cuentan bien cruzando la medianoche (22:00–06:00 = 8 h) y el detalle del día dice «termina al día siguiente». En el modo operativo se ve «(día siguiente)».
- El **home por horas** sigue dentro del mismo día. Para estos horarios el cumplimiento solo mide que se conecte (no horas).
- Pendiente de revisar: cómo se registra la conexión de quien cruza la medianoche en el modo operativo.
- Cambian `app/routers/operativo.py`, `app/routers/checadas.py`, `app/operativo/store.py`, `app/asistencia/extemporaneo.py`, `app/frontend/dashboard.html` y `app/frontend/operativo.html`.

## Jornada extemporánea: presencial o home office
- En Liderazgo y en las campañas, la incidencia ahora tiene **dos opciones**: «Jornada extemporánea presencial (checador)» y «Jornada extemporánea home office (dash)». Se les pone el horario (ej. 22:00 a 06:00).
- **Presencial:** el checador marca asistencia si llega dentro del horario programado (hasta el minuto 11); después, retardo. **Home office:** la asistencia sale de su conexión en el dash (con foto y ubicación).
- Ese día el horario que manda es el extemporáneo, no el de plantilla (antes salía «retardo de 771 min» por medirlo contra las 09:00 de RH). El retardo de la ficha también se recalcula contra el horario del dash.
- En la cuadrícula de asistencia la jornada extemporánea se marca con una **H azul** si es home office y una **P roja** si es presencial (el home programado normal sigue con su H azul).
- La lista de incidencias va en **orden alfabético** y «Guardia de fin de semana (en casa)» ahora se llama «Guardia home office».
- «Quitar home programado» y «Quitar horario extemporáneo» ya no están en la lista de incidencias: son botones («Quitar home programado», «Quitar jornada extemporánea») que solo aparecen si ese día ya tiene esa programación. La guardia (G/GP) solo se ofrece en sábado y domingo.
- **Turnos de madrugada (22:00 a 06:00):** las checadas de después de la medianoche son la **salida del turno del día anterior**, no una entrada del día nuevo. Antes, quien entraba el 8 a las 22:00 y checaba a las 00:00 del 9 recibía una asistencia el 9 que todavía no le tocaba (hoy entra a las 22:00). Aplica a quien tiene horario de madrugada y a quien tiene una jornada extemporánea que cruza la medianoche.
- **Supervisores que salían «Sin conexión» con el aviso «No tienes home programado»:** la causa era que su checada de hoy (RH aún no evalúa el día en curso) no se veía como biométrico. Ahora sí, y además el dash revisa cada 90 s (y el modo operativo cada 60 s) y el contador arranca solo en cuanto llega su checada, sin foto ni ubicación.
- Quien checa en el biométrico el mismo día ya no recibe la petición de foto: la checada de hoy (aún sin evaluar por RH) ahora cuenta.
- Cambian además `app/routers/asistencia.py`, `app/asistencia/registro.py`, `app/operativo/store.py` y `tests/test_parche_19_0_6.py`, `test_parche_19_0_7.py`.

## Intercos: tipificaciones y reglas de Jan
- Cada folio que viene de la **carga de Intercos** solo ofrece (al ejecutivo y a Janet) estas tipificaciones, en el panel de facturas y en la plantilla de carga: **Factura enviada** (ya se envió: proceso cerrado), **No envía mesa de control** (tienen una escala de Iscala que no se envía: se cierra el proceso con esa categoría) y **Pendiente emisión de re-fac y/o cancelación (Diana/OM)** (se canceló la factura: sigue abierta). «Sin acción» es el estado de arranque (aún no se envía).
- Cierran: Factura enviada y No envía mesa de control. El servidor rechaza cualquier otra tipificación sobre un folio de Intercos. Las facturas de las zonas (DF, MY, MI) y Complementos no cambian.
- Cambian `app/facturas/motor.py`, `app/frontend/auxiliares.html`, `app/frontend/operativo.html`.

## Marcha atrás
Reponer del 19.0.7: `app/routers/checadas.py`, `app/operativo/store.py`, `app/asistencia/extemporaneo.py`, `app/frontend/dashboard.html`, `app/facturas/motor.py`, `app/routers/facturas.py`, `app/routers/operativo.py`, `app/operativo/facturas.py`, `app/frontend/operativo.html`, `app/frontend/auxiliares.html` y `tests/test_facturas_motor.py`, `tests/test_parche_19_0_6.py` y `tests/test_parche_19_0_7.py`; borrar `tests/test_parche_19_0_8.py`.

## Archivos
`app/facturas/motor.py`, `app/routers/facturas.py`, `app/routers/operativo.py`, `app/operativo/facturas.py`, `app/frontend/operativo.html`, `app/frontend/auxiliares.html`, `app/routers/checadas.py`, `app/operativo/store.py`, `app/asistencia/extemporaneo.py`, `app/frontend/dashboard.html`, `tests/test_facturas_motor.py`, `tests/test_parche_19_0_6.py`, `tests/test_parche_19_0_7.py`, `tests/test_parche_19_0_8.py` (nuevo).

## Tipificador de facturas: el estatus elegido ya no se regresa solo
El panel de facturas se repintaba cada 30 s y le devolvía al agente el último estatus guardado (por ejemplo «Factura enviada») mientras redactaba el comentario. Ahora, una vez que el agente elige un estatus, se respeta sin límite de tiempo hasta que guarde o regrese la factura. Aplica en el modo operativo y en Auxiliares. Archivos: `app/frontend/operativo.html`, `app/frontend/auxiliares.html`.

## Tickets de Conekta: preguntas, comentarios, historial y bitácora descargable
- **Orden de la tarjeta:** ticket trabajando → SMB/Enterprise y tipo (en el mismo renglón) y hora de llegada → historial del ticket → comentario → estatus (En espera de cliente, Escalado, Resuelto).
- **Preguntas dentro de la tarjeta del ticket.** El agente pega el número y pulsa «Tomar ticket»; en la tarjeta le salen tres preguntas: **¿SMB o Enterprise?**, **¿qué tipo de ticket es?** (las 125 subcategorías de la pestaña Tipificaciones de la bitácora, agrupadas por categoría) y **a qué hora llegó el ticket** (un reloj). La hora llega vacía a propósito: el agente tiene que poner la hora real en que entró el ticket. Los botones **En espera de cliente / Escalado / Resuelto** están siempre activos: si el agente los pulsa sin haber contestado las preguntas, se le avisa qué falta; si ya las llenó, se guardan y se aplica el estatus en un solo clic (el servidor tampoco acepta el estatus sin esos datos). Con «Cambiar» corrige sus respuestas.
- La hora de llegada no la ve nadie más que Dirección en la bitácora: con ella se calcula cuánto tardó el agente en tomar el ticket. Si la hora que pone todavía no ha llegado, se toma como de ayer (tickets de la noche anterior).
- **Comentarios.** Cada ticket tiene su caja de comentario (qué pasó y qué sigue; con palabras, no solo números).
- **Historial de movimientos de cada ticket**, con el mismo diseño que el historial de facturas de IR (línea de tiempo con el total y cuánto duró cada estatus): quién lo tomó, qué datos registró, cuándo lo dejó en espera, lo retomó, lo escaló o lo resolvió, y cada comentario, con hora. Los agentes de la campaña lo ven en la tarjeta («Historial del ticket») y pueden consultar el de cualquier otro ticket con «Ver el historial de otro ticket».
- **Bitácora descargable.** En **Historial de cargas** hay una tarjeta «Bitácora de tickets de los agentes» (desde / hasta → Descargar), y el mismo botón sigue en el panel «Tickets en vivo». Baja un CSV (abre en Excel) con fecha, agente, ticket, segmento, categoría, subcategoría, estatus, SLA y estatus esperados, hora que llegó, hora que lo tomó, minutos que tardó en tomarlo, hora de fin, minutos trabajados, minutos al primer contacto, si pidió ayuda, renovaciones y comentarios.
- No pide SQL: las tablas nuevas (`aux_ticket_tipo`, `aux_ticket_mov`) se crean solas. Los tickets tomados antes del parche salen sin segmento, categoría ni hora de llegada.
- Archivos: `app/auxiliares/store.py`, `app/auxiliares/tickets.py`, `app/routers/auxiliares.py`, `app/frontend/auxiliares.html`, `app/frontend/dashboard.html`, `tests/test_tickets_tipo.py`.


## La manita: avisar al supervisor que necesito ayuda

- En la tarjeta del ticket (agente de Conekta) se quitaron «Marcar primer contacto» y «Pedir ayuda al supervisor». Ahora hay una **manita**: al pulsarla el supervisor recibe una **notificación flotante** en su panel («Fulano necesita ayuda · Ticket #… · lo pidió a las …») con el botón «Enterado».
- La notificación sale en cualquier sección del dashboard (Supervisor y Dirección) y se quita sola cuando el ticket se resuelve o se escala. Se revisa cada 6 segundos.
- Servidor: `GET /api/auxiliares/{campaña}/tickets/ayudas` (solo supervisor/Dirección). No hay tablas nuevas.
- El primer contacto ya no se marca desde la pantalla del agente (la columna queda vacía en la bitácora descargable).
