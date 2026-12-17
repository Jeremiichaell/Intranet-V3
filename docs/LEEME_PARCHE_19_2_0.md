# Parche 19.2.0 — Incidencias de asistencia + Mis pendientes y Mis KPIs del agente

Incluye todo el 19.1.4 (ficha de incidencias: quién y cuándo cambió a mano la asistencia o el retardo; el home de un agente puede ser retardo).

## Nuevo: portal del agente (Conekta), con datos reales de la bitácora
- **Mis tickets → switch «Registro / Pendientes»**. En Pendientes el agente ve sus tickets En Espera o Escalados de la hoja *Tickets Diarios* y marca cada uno: **Cerrado / Sigue en espera / Escalado**, con comentario obligatorio. Se envían en lote con «Enviar cambios».
- **Mis KPIs** (pestaña propia junto a Operativo): anillos de Calidad, CSAT, 1ª respuesta y Respuesta final, con Hoy (por omisión) / Semana / Mes, contadores *Pendientes al día / Cerrados hoy / Siguen escalados*, y en cada KPI «Ver más» (cuánto suma o resta al promedio de Conekta, mejor y peor mes, qué trabajar). Salen de la hoja *KPIs Diarios*.
- Lo que el agente marca **cuenta como dato real**: al siguiente refresco (cron de cada hora o «Actualizar datos ahora») baja Pendientes y sube Producción. **El libro real de SharePoint no se toca.**
- Las marcas se guardan en `auxiliares_pendientes.json` dentro de `ASISTENCIA_DATA_DIR` (la app lo crea sola; **no hay tablas nuevas ni SQL**).
- Si la bitácora ya trae el cierre de ese ticket, la marca no se vuelve a aplicar (no se cuenta doble).

## Nuevo: Historial de cargas de Conekta
- Tarjeta **«Lo que marcaron los agentes en Mis pendientes»**: Excel en tiempo real (ticket, agente, subcategoría, estatus anterior, lo que marcó, comentario, fecha y hora, *Ya cruzado en la bitácora*) para cruzarlo a mano con el libro real.
- La ven Jeremy y los correos de la variable de entorno **`PENDIENTES_CIERRES_CORREOS`** (separados por coma). Por omisión: jeremy.resendiz@, ramses.sanchez@, mariana.ramirez@ y adrian.vazquez@grupocsi.com. Esas personas ven en Historial de cargas las dos descargas (la bitácora de tickets de los agentes, con su subcategoría y estatus, y esta de cierres); las cargas y el «Deshacer» siguen solo para Jeremy. Para cambiar la lista, poner los correos completos en esa variable y reiniciar el sitio.

## Archivos
`app/asistencia/registro.py`, `app/asistencia/store.py`, `app/routers/asistencia.py`, `app/routers/auxiliares.py`, `app/routers/bitacora.py`, `app/auxiliares/pendientes.py` (nuevo), `app/data/pendientes_export.py`, `app/data/pipeline.py`, `app/frontend/dashboard.html`, `app/frontend/auxiliares.html`, `tests/test_parche_19_1_4.py`, `tests/test_parche_19_0_5.py`, `tests/test_parche_19_2_0.py`.

## Marcha atrás
Reponer los archivos del 19.1.3, borrar `app/auxiliares/pendientes.py` y `tests/test_parche_19_2_0.py`. `auxiliares_pendientes.json` puede quedarse o borrarse.

## Para validar
1. Como agente de Conekta: Mis tickets → Pendientes → marcar uno como Cerrado con comentario → aparece en «Marcados hoy».
2. Como Jeremy: Historial de cargas → descargar el Excel y ver ese ticket.
3. Después de «Actualizar datos ahora»: baja el pendiente en el dash.
4. Mis KPIs muestra los números del agente.
