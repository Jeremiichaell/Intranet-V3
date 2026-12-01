# Parche 19.0 · Desayuno, Tickets en vivo (Conekta), Producción/Pendientes/KPIs para campañas nuevas, trazabilidad de facturas (Ingersoll Rand · Mesa de Facturación), liquid glass y color por campaña

Se instala **encima del 18.29**. Copiar las carpetas `app/`, `tests/` y `tools/` sobre `backend/` y reiniciar el servicio.
**Crea una tabla nueva (`aux_ticket`)**: el servicio la crea sola al arrancar (`create_all`). Si el usuario de la base no puede crear tablas, ejecutar `05_aux_ticket.sql` (incluido en el zip; trae SQLite, PostgreSQL, SQL Server y MySQL). **No modifica ninguna tabla existente.**
La bitácora con el layout nuevo de Tickets Diarios ya está en SharePoint (el 18.29 la lee); este parche no pide cambios en el Excel.

## 1 · Perfil del agente (todas las campañas)
- **Desayuno** entre Comida y Personal: 15 min, aviso a los 3 restantes, **una vez al día**, solo para quien entra **antes de las 11:00** (se mide con el inicio de su turno; sin turno, con la hora real de inicio). El servidor lo valida (409). En los resúmenes del supervisor cuenta como comida. Variables opcionales: `AUXILIARES_LIM_DESAYUNO` (15) y `AUXILIARES_AVISO_DESAYUNO` (3).
- Liquid glass en todo el perfil (tarjetas, cuadros de texto, pestañas, botones apagados en reposo con destello al acercarse).

## 2 · Conekta · Tickets en vivo
- El agente registra hasta 6 tickets a la vez; cada uno pasa por trabajando, espera, escalado, cerrado o vencido, con semáforo (ámbar 20 min, rojo 30, tope 35 + 2 de gracia). Mientras tiene uno trabajando su estado es «Con ticket». Escalar o cerrar libera cupo.
- Pantalla del agente con tres píldoras: Operativo, Mi récord y Solicitudes (calendario del mes).
- Panel «Tickets» del supervisor: tarjeta por agente con estado, atendiendo contra capacidad, tickets trabajando y resumen del día. La conciliación contra Tickets Diarios se revisa al cierre, no el mismo día.
- Activa solo para las campañas de `AUXILIARES_TICKETS_CAMPANAS` (por defecto `conekta`). Los parámetros (ámbar, rojo, tope, gracia, máximo…) viven en `data/asistencia/auxiliares_tickets.json`, que se crea solo; solo los edita Dirección.
- **Tabla nueva `aux_ticket`** (ver arriba).

## 3 · Producción, Pendientes y KPIs para campañas nuevas
- Cuestionario de bienvenida al crear la campaña (actividad, procesos, SLA por proceso, zonas, capacidad, horario); layout descargable; carga con vista previa, avisos y «Deshacer» (Historial de cargas único con los módulos de la campaña).
- Tres estados: Resuelto, Escalado y Pendiente. Procesos con SLA propio; KPIs de SLA, Cumplimiento de atención y Calidad; Excel de pendientes; mismo diseño y selector día/mes/año que Conekta.
- Los datos viven en archivos JSON bajo `data/asistencia/` (carpeta de escritura del servicio). **Conekta no cambia.**

## 4 · Ingersoll Rand · Mesa de Facturación (trazabilidad de facturas)
- Supervisora: pestaña Facturas (buscador con historial, embudo por estatus, reparto por zona, bitácora por mes con Resumen, Concentrado y Tiempo por fase; con todas las zonas baja un .zip con un Excel por zona).
- Dos cargas por zona (DF, MY, MI) con **plantilla descargable** (columnas del tracker de Mesa de control, lista de estatus y «Quién lo trabajó»): la **diaria** (Historial de cargas; toda factura nueva nace «Sin acción») y la del **tracker** (Producción; entra con su estatus). En las dos, **lo último que sube la supervisora manda**: si el estatus cambió, se agrega un movimiento a nombre de quien lo trabajó.
- Ejecutivo: barra Facturas dentro de Operativo; busca, tipifica con comentario obligatorio y estado nuevo «Trabajando» (no puede finalizar su jornada con una factura abierta; se recupera si pierde la señal).
- Cierran solo «Factura enviada», «Factura enviada Portal» y «Pagado». Producción y Pendientes de esa campaña se derivan de las facturas. El rastreo empieza el día de la carga.
- Se enciende solo en campañas cuyo nombre trae «factur» o «mesa de control».

## 5 · Diseño de todo el dashboard
- Liquid glass en menús, desplegables, cuadros de texto, tarjetas, pastillas y botones; **color propio por campaña** (punto junto al nombre y acento en el borde del cristal).
- **Tipografía San Francisco** (bloque `<style id="font-sf-prueba">` al final de `dashboard.html`): en equipos Apple se ve San Francisco; en Windows cae a la fuente del sistema. Para quitarla basta borrar ese bloque.

## 6 · Correcciones
- Borroso al hacer zoom (se quitó `backdrop-filter` del marco grande).
- Producción y Seguimiento de pendientes ya no muestran «null» para agentes dados de baja (`pipeline.tipos_conocidos`).
- Estado «Trabajando» ya no queda pegado tras perder la señal.
- `tools/convertir_tickets_layout.py`: ignora marcas invisibles en las horas (afectaban 352 horas de recepción) y acepta `--recepcion FILA=AAAA-MM-DD` además de `--cierre`.
- Prueba `test_parche_18_24::test_agente_de_campana_nueva_ve_su_record_y_pide_vacaciones`: ya pide el récord del mes de la fecha capturada (fallaba los días 1 y 2 de cada mes).

## Archivos
Nuevos: `app/auxiliares/tickets.py`, `app/facturas/` (`__init__`, `motor`), `app/produccion/` (`__init__`, `motor`), `app/routers/facturas.py`, `app/routers/produccion.py`, `tests/test_tickets_en_vivo.py`, `tests/test_auxiliares_desayuno.py`, `tests/test_facturas_motor.py`, `tests/test_produccion_motor.py`, `tests/test_produccion_sin_tipo.py`, `05_aux_ticket.sql` (raíz del zip).
Modificados: `app/auxiliares/{store,limites}.py`, `app/routers/{auxiliares,campanas}.py`, `app/data/pipeline.py`, `app/guardias/push.py`, `app/main.py`, `app/frontend/{dashboard,auxiliares}.html`, `tools/convertir_tickets_layout.py`, `tests/test_parche_18_24.py`, `tests/test_parche_18_25.py`, `tests/conftest.py`.

## Cómo probar tras instalar
1. `pytest tests/` en el servidor: debe pasar todo (con el 18.29 pasaron 685, 2 omitidas y 1 falla de fecha que este parche ya corrige). En la copia de desarrollo pasan 642 y se omiten 9: `tests/conftest.py` ahora avisa y omite las pruebas de correo (el `mailer.py` de desarrollo es un stub) y los módulos que necesitan archivos que solo existen en el servidor (`fake_asistencia_api.py`, `test_seguimiento.py`). En el servidor no se omite nada.
2. Arrancar el servicio y revisar el log: no debe haber errores y debe existir la tabla `aux_ticket`.
3. Perfil de un agente de Conekta: aparecen las tres píldoras y, en Operativo, «Mis tickets». Cualquier agente que entre antes de las 11:00 ve «Desayuno» entre Comida y Personal.
4. Dashboard, Conekta: Producción, KPIs y Pendientes iguales que antes (las cifras no cambian; solo desaparece el «null» de los agentes dados de baja).
5. Selector de campañas: cada una con su punto de color.

## Marcha atrás
Reponer los archivos del 18.29. La tabla `aux_ticket` puede quedarse (nada del 18.29 la usa). Los archivos JSON de `data/asistencia/` (facturas, producción, auxiliares_tickets) los ignora el 18.29.

## Pendiente (no entra en 19.0)
- Conciliación de los tickets en vivo contra la bitácora de Conekta; SLA de facturas; capacidad por proceso; histórico de Data MX/MY/MI; nombre de la campaña en la cabecera del agente; registro de eventos del agente en todas las campañas.
