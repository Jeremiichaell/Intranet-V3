# Parche 19.0.9 · Tickets de Conekta (preguntas, comentarios, historial, bitácora, manita de ayuda) y tipificador de facturas

Se instala sobre el 19.0.8. No hay que correr SQL: las dos tablas nuevas (`aux_ticket_tipo`, `aux_ticket_mov`) las crea el sistema al arrancar.

## Tipificador de facturas: el estatus elegido ya no se regresa solo
El panel de facturas se repintaba cada 30 s y le devolvía al agente el último estatus guardado (por ejemplo «Factura enviada») mientras redactaba el comentario. Ahora, una vez que el agente elige un estatus, se respeta sin límite de tiempo hasta que guarde o regrese la factura. Aplica en el modo operativo y en Auxiliares. Archivos: `app/frontend/operativo.html`, `app/frontend/auxiliares.html`.

## Tickets de Conekta: preguntas, comentarios, historial y bitácora descargable
- **Orden de la tarjeta:** ticket trabajando → SMB/Enterprise y tipo (en el mismo renglón) y hora de llegada → historial del ticket → comentario → estatus (En espera de cliente, Escalado, Resuelto).
- **Preguntas dentro de la tarjeta del ticket.** El agente pega el número y pulsa «Tomar ticket»; en la tarjeta le salen tres preguntas: **¿SMB o Enterprise?**, **¿qué tipo de ticket es?** (las 125 subcategorías de la pestaña Tipificaciones de la bitácora, agrupadas por categoría) y **a qué hora llegó el ticket** (un reloj). La hora llega vacía a propósito: el agente tiene que poner la hora real en que entró el ticket. Los botones **En espera de cliente / Escalado / Resuelto** están siempre activos: si el agente los pulsa sin haber contestado las preguntas, se le avisa qué falta; si ya las llenó, se guardan y se aplica el estatus en un solo clic (el servidor tampoco acepta el estatus sin esos datos). Con «Cambiar» corrige sus respuestas.
- La hora de llegada no la ve nadie más que Dirección en la bitácora: con ella se calcula cuánto tardó el agente en tomar el ticket. Si la hora que pone todavía no ha llegado, se toma como de ayer (tickets de la noche anterior).
- **Sin límite de tiempo, sin perder lo escrito.** Lo que el agente va eligiendo o escribiendo en un ticket (SMB/Enterprise, subcategoría, hora y comentario) se queda hasta que pulse el estatus, sin importar cuánto tarde ni si abre otro ticket y regresa: cada ticket guarda su borrador.
- **Comentarios.** Cada ticket tiene su caja de comentario (qué pasó y qué sigue; con palabras, no solo números).
- **Historial de movimientos de cada ticket**, con el mismo diseño que el historial de facturas de IR (línea de tiempo con el total y cuánto duró cada estatus): quién lo tomó, qué datos registró, cuándo lo dejó en espera, lo retomó, lo escaló o lo resolvió, y cada comentario, con hora. Los agentes de la campaña lo ven en la tarjeta («Historial del ticket») y pueden consultar el de cualquier otro ticket con «Ver el historial de otro ticket».
- **Bitácora descargable.** En **Historial de cargas** hay una tarjeta «Bitácora de tickets de los agentes» (desde / hasta → Descargar), y el mismo botón sigue en el panel «Tickets en vivo». Baja un CSV (abre en Excel) con fecha, agente, ticket, segmento, categoría, subcategoría, estatus, SLA y estatus esperados, hora que llegó, hora que lo tomó, minutos que tardó en tomarlo, hora de fin, minutos trabajados, minutos al primer contacto, si pidió ayuda, renovaciones y comentarios.
- No pide SQL: las tablas nuevas (`aux_ticket_tipo`, `aux_ticket_mov`) se crean solas. Los tickets tomados antes del parche salen sin segmento, categoría ni hora de llegada.
- Archivos: `app/facturas/motor.py`, `app/routers/checadas.py`, `app/auxiliares/store.py`, `app/auxiliares/tickets.py`, `app/routers/auxiliares.py`, `app/frontend/auxiliares.html`, `app/frontend/dashboard.html`, `tests/test_tickets_tipo.py`.


## La manita: avisar al supervisor que necesito ayuda

- En la tarjeta del ticket (agente de Conekta) se quitaron «Marcar primer contacto» y «Pedir ayuda al supervisor». Ahora hay una **manita**: al pulsarla el supervisor recibe una **notificación flotante** en su panel («Fulano necesita ayuda · Ticket #… · lo pidió a las …») con el botón «Enterado».
- La notificación sale en cualquier sección del dashboard (Supervisor y Dirección) y se quita sola cuando el ticket se resuelve o se escala. Se revisa cada 6 segundos.
- Servidor: `GET /api/auxiliares/{campaña}/tickets/ayudas` (solo supervisor/Dirección). No hay tablas nuevas.
- El primer contacto ya no se marca desde la pantalla del agente (la columna queda vacía en la bitácora descargable).

## Intercos: los folios que ya estaban cargados también quedan con las 3 tipificaciones
- Al subir el Excel de **Intercos**, un folio que ya existía (cargado antes como Facturas, o en una carga anterior) conservaba su proceso viejo y seguía mostrando **todas** las tipificaciones. Ahora el layout de Intercos manda: esos folios pasan a Intercos y solo ofrecen **Factura enviada**, **No envía mesa de control** y **Pendiente emisión de re-fac y/o cancelación (Diana/OM)**. Lo que se carga sin estatus nace «Sin acción».
- Después de instalar, **hay que volver a subir el Excel de Intercos** (Historial de cargas → proceso Intercos): los folios repetidos se actualizan solos y no se duplica nada.
- Cambia `app/facturas/motor.py`.

## Complementos: solo cuatro estatus
- En las piezas que vienen de la **carga de Complementos** solo se ofrecen (al ejecutivo y a Janet, en el panel y en la plantilla de carga): **Complemento enviado** (resuelve la pieza), **Complemento sin ID / entrada**, **Error en complemento** y **Error en portal** (siguen abiertas). Lo que se carga sin estatus nace «Sin acción». El servidor rechaza cualquier otro estatus sobre una pieza de Complementos.
- En el Excel se reconocen esas cuatro; los estatus que ya se usaban («Enviado por correo», «Correo y portal», «Subido a portal») se cargan como **Complemento enviado**, y el «OK» de la Mesa de ayuda sin otro estatus también cuenta como enviado.
- Igual que con Intercos: **hay que volver a subir el Excel de Complementos** para que las piezas que ya estaban cargadas pasen a estas opciones. El catálogo de Facturas no cambia.
- Cambian `app/facturas/motor.py`, `tests/test_parche_19_0_5.py` y `tests/test_parche_19_0_8.py`.

## Asistencia de supervisores sin home programado (Liderazgo y administración)
- Quien **no tiene home programado es presencial**: su asistencia sale del **checador**. Antes, si se conectaba en el modo operativo, esa conexión sustituía su entrada del checador y la ficha decía «Entrada Home / Salida Home · sigue conectado» (origen Plataforma) y le daba asistencia por la conexión.
- Ahora, sin home programado, la conexión **solo marca conexión**. Cuenta como bloque Home únicamente si queda claramente fuera de su turno del checador (por ejemplo checó de 9 a 18 y trabaja home de 19 a 21). Sin checada, esa conexión no le da asistencia.
- Con home programado (día, por horas o jornada extemporánea en home) todo sigue igual. Se calcula al leer, así que **corrige también los días anteriores** sin tocar datos.
- La regla de retardo no cambia: entrada hasta el minuto 11 del horario = asistencia (09:11 con horario 09:00 es asistencia; 09:12 ya es retardo).
- Cambian `app/routers/checadas.py` y `tests/test_parche_19_0_9.py` (nuevo).

## Archivos
`app/auxiliares/store.py`, `app/auxiliares/tickets.py`, `app/routers/auxiliares.py`, `app/frontend/auxiliares.html`, `app/frontend/dashboard.html`, `app/frontend/operativo.html`, `tests/test_parche_19_0_5.py`, `tests/test_parche_19_0_8.py`, `tests/test_parche_19_0_9.py`, `tests/test_tickets_tipo.py`.

## Marcha atrás
Reponer del 19.0.8 los archivos de arriba (`tests/test_parche_19_0_9.py` se borra). Las tablas `aux_ticket_tipo` y `aux_ticket_mov` pueden quedarse (el 19.0.8 no las usa).
