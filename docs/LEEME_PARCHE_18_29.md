# Parche 18.29 · Tickets Diarios con el layout de Conekta (en el Excel y en «Cargar datos»), 1ª Respuesta y Respuesta Final desde los tickets, «Pendientes» con uno de más, «Mi día» vacío en Home office, fecha de corte de las vacaciones y récord del agente igual al panel

Se instala **encima del 18.28**. Copiar las carpetas `app/`, `tests/` y `tools/` sobre `backend/` y reiniciar el servicio. **No crea tablas y no pide SQL.**
Antes de reiniciar hay que **subir a SharePoint la bitácora con el layout nuevo** (sección 1). Con el archivo viejo el dash sigue funcionando igual: el código entiende los dos layouts.

## 1 · Tickets Diarios con el layout del reporte de Conekta
La hoja pasa a: `Estatus | ID | Fecha Asignacion | Agente | Fecha inicio | Fecha Primer contacto | Fecha Fin | Hora de asignacion | Fecha de cierre | Hora de cierre | Tipificacion | 1er contacto en segundos | Respuesta final minutos | Tipo de Agente (auto) | Categoría (auto) | SLA Esperado (auto)| Notas`
- Se captura (o se pega del reporte): Estatus, ID, Fecha Asignacion, Agente, Fecha inicio, Fecha Primer contacto, Fecha Fin y Tipificacion.
- Se calculan solas (fórmula en Excel): Hora de asignacion = hora de Fecha inicio · Fecha y Hora de cierre = de Fecha Fin · 1er contacto en segundos = Primer contacto − inicio · Respuesta final minutos = Fin − Primer contacto. Ejemplo: inicio 23/11 08:00, primer contacto 08:15, fin 09:34 → **900 s** y **79 min**.
- **El dash no depende de las fórmulas del Excel:** vuelve a calcular todo a partir de las fechas capturadas (`normaliza_tickets` en `app/data/pipeline.py`).
- «Recibidos» de un día cuenta por **Fecha inicio**; «cerrado» por **Fecha Fin**.
- Los 4,670 tickets que ya existían se convirtieron sin perder nada: Fecha inicio = Fecha + Hora de Recepción, Fecha Fin = Fecha + Hora de Cierre, ID = Folio de Conekta; el «ID de Ticket» y la «llegada» anteriores, si traían dato, pasaron a **Notas**. Aún no traen «Primer contacto» (no se capturaba), así que sus tiempos siguen saliendo de lo capturado a mano en KPIs Diarios.
- La fórmula de «Tipo de Agente (auto)» ahora busca en **toda** la hoja Agentes (antes llegaba solo hasta la fila 12).
- Se quitaron los comentarios (globitos) de los encabezados viejos; ya no aplicaban a las columnas nuevas.

## 2 · KPIs: 1ª Respuesta (seg) y Respuesta Final (min) salen de los tickets
Por agente y por día de **Fecha inicio**, promedio de los tickets que traen Primer contacto (y Fin para la Respuesta Final). Donde hay dato de tickets manda sobre lo capturado a mano; donde no lo hay (el histórico) se respeta lo que ya estaba. Si un agente-día tiene tickets con tiempos pero no tenía renglón en KPIs Diarios, se crea (sin Calidad ni CSAT). **Calidad y CSAT no cambian: siguen capturándose en KPIs Diarios.** Funciones: `integra_tiempos_kpi` (pipeline) y `fila_ticket` (overlay) para lo cargado desde el dash.

## 3 · «Pendientes» con uno de más
Causa: un ticket «Resuelto» con la Fecha de Cierre mal escrita en el futuro (2062 en lugar de 2026, fila 4615) contaba como abierto. Ahora una fecha de cierre posterior a mañana se ignora (queda en el log como AVISO con la fila) y el ticket pasa a «resuelto sin fecha de cierre», que no es pendiente. Con la bitácora de hoy: En Espera = 146 y el dash ya muestra 146 (antes 147).
Otros dos datos mal escritos que el log ya avisaba y siguen sin fecha de cierre: fila 4443 («19/11/20260») y fila 4576 («25/11/206»). Conviene corregirlos en el Excel.

## 4 · Calidad y CSAT
Revisado contra los datos reales: **el dash lee cada columna con su nombre** (Calidad (%) → tarjeta Calidad, CSAT (%) → tarjeta CSAT) y la columna «Calidad (%)» coincide con el puntaje de Calidad Interna (434 de 512 agente-día exactos; la de CSAT, 179). No hay una inversión en el código ni en el Excel. Pendiente confirmar con un ejemplo concreto de la pantalla qué se ve invertido (ver notas al final).

## 5 · «Mi día» vacío en la pantalla del agente en Home office
En `auxiliares.html`, `pinta()` redeclaraba `AV` (variable de los avisos push) y la tapaba; con la jornada Home abierta lanzaba `TypeError` antes de pintar «Mi día». La variable local ahora es `avl`.

## 6 · «Cargar datos» (Producción y KPIs) con las columnas nuevas
- **Producción → Tickets Diarios:** la plantilla es ahora la del reporte de Conekta: `Estatus, ID, Fecha Asignacion, Agente, Fecha inicio, Fecha Primer contacto, Fecha Fin, Tipificacion` (las columnas calculadas vienen en verde). El **agente se pone por nombre** (se resuelve contra el catálogo, igual que en el Excel; ya no se pide el No. de Empleado). Fecha y hora van juntas en una celda: se aceptan `AAAA-MM-DD HH:MM` y `DD/MM/AAAA HH:MM`. Se puede subir directo el reporte de Conekta: las columnas calculadas que traiga se ignoran y se recalculan.
- Reglas nuevas: el primer contacto no puede ser anterior al inicio ni posterior al cierre; debe traer fecha y hora; un «Resuelto» sin Primer contacto se carga con un **aviso** (no cuenta para 1ª Respuesta ni Respuesta Final). La Fecha Asignacion es opcional. Un ticket ya cargado se **actualiza** si ahora trae Primer contacto (antes se habría ignorado como «ya cargado»).
- **KPIs:** Calidad (%) y CSAT (%) siguen capturándose. «1ª Respuesta (seg)» y «Respuesta Final (min)» pasan a ser **opcionales** (columnas marcadas «(auto)»): salen de Tickets Diarios y solo se capturan si ese día no hay tickets con esos datos.
- **Calidad Interna:** sin cambios.
- Lo cargado se guarda en la base `bitacora` (tabla de lotes de siempre; no hay cambio de tablas). El servidor entiende tanto el layout de columnas nuevo como el anterior, así que una plantilla vieja que alguien tenga guardada sigue funcionando.
- Probado de punta a punta en un entorno local: plantilla → revisión → carga → recálculo → KPI del agente y pendientes.

## 7 · Vacaciones: la columna «TOTAL DE DÍAS DISPONIBLES» y la fecha de corte
El archivo de Recursos Humanos se lee por el encabezado **«TOTAL DE DÍAS DISPONIBLES A LA FECHA DE HOY»** (la columna G); se verificó con el archivo actual (Arleny = 9). El dash descuenta de ese total las vacaciones capturadas **después de la fecha de corte**. Hasta ahora el corte era siempre el día de la carga, así que un archivo cuyo total ya estaba cerrado a una fecha anterior descontaba de menos o de más. En **Headcount → Saldos de vacaciones** hay ahora un campo **«El total del archivo es al…»** (vacío = hoy): se indica la fecha a la que corresponde la columna G y las vacaciones de días posteriores se descuentan. Ejemplo: G = 9 al 24/11 y una vacación tomada el 25/11 → disponibles 8. (`POST /api/vacaciones/saldos` acepta `corte` AAAA-MM-DD; no puede ser futura.) **Con el archivo del 26-nov (`Copia de VACACIONES INO.xlsx`) el total corresponde al 24 de noviembre**: el parche trae `app/asistencia/saldos_semilla.json` ya generado con **corte 2026-11-24** (Arleny: 9 al 24/11; con una vacación el 25/11 queda en 8). La semilla solo se usa si en el servidor nunca se cargó un archivo desde Headcount. **Si ya se cargó uno** (existe `data/asistencia/saldos/saldos.json`, lo normal), la semilla se ignora: entra a Headcount → Saldos de vacaciones, escribe **24/11/2026** en «El total del archivo es al…» y vuelve a cargar `Copia de VACACIONES INO.xlsx`.

## 8 · El récord del agente toma lo que el supervisor tiene en su panel
El récord del agente (Mi asistencia) buscaba lo que el supervisor capturó de esa persona solo por su número o por su nombre idéntico. Si el supervisor la tiene en un renglón con otro nombre (un apellido de menos, un nombre editado en Equipo) su asistencia puesta a mano (AM), su retardo a mano o sus vacaciones **no llegaban al agente** y le salía FI o R aunque en el panel dijera A. Ahora se aplica la misma regla con la que el panel junta los renglones: mismo número, mismas palabras en otro orden o las palabras de uno dentro del otro (mínimo dos, sin que sea otro número de empleado); si la persona está repartida en varios renglones se juntan y el último manda. Lo que el supervisor o administrativo pone a mano (AM, RM, D, V, VU, FJ, FI, INCG) manda sobre las checadas, igual que en el panel.

## Archivos
Nuevos: `tools/convertir_tickets_layout.py`, `tests/test_parche_18_29.py`.
Modificados: `app/data/pipeline.py`, `app/bitacora/{overlay,migrar,validar}.py`, `app/asistencia/{saldos,registro}.py`, `app/routers/vacaciones.py`, `app/frontend/{dashboard,auxiliares}.html` (las plantillas .xlsx de Tickets y KPIs van incrustadas en `dashboard.html`).
`tools/convertir_tickets_layout.py ENTRADA.xlsx SALIDA.xlsx [--cierre FILA=AAAA-MM-DD]` convierte la hoja Tickets Diarios de cualquier copia de la bitácora (solo toca esa hoja; gráficas y demás hojas quedan intactas).

## Cómo probar tras instalar
1. `pytest tests/test_parche_18_29.py` (24 pruebas). En la copia completa fallan solo las 6 de correo y 5 módulos no cargan por archivos que solo existen en el servidor, igual que en 18.28.
2. Subir la bitácora nueva a SharePoint, esperar la actualización y revisar Producción → Pendientes: debe coincidir con los «En Espera» de la hoja.
3. Capturar en un ticket nuevo «Fecha Primer contacto» y «Fecha Fin»: al actualizar, KPIs → 1ª Respuesta y Respuesta Final del agente y del día reflejan esos tiempos.
4. Agente en Home office con la jornada abierta: «Mi día» se pinta (recargar con Ctrl+F5).

## Marcha atrás
Reponer los archivos modificados del 18.28 y usar la bitácora anterior (el código del 18.28 no entiende el layout nuevo).

## Pendiente
- Cuando el 18.29 esté instalado: bajar la bitácora vigente de SharePoint, convertirla con `tools/convertir_tickets_layout.py` y sobrescribirla con el mismo nombre (así se conserva el historial de versiones).
- Calidad/CSAT: confirmar el ejemplo de lo que se ve invertido.
- Hoy `Calidad Interna` y el resto de hojas siguen en el Excel; a futuro la fuente puede pasar a la base (migración de la pestaña «Migración» del dash).
