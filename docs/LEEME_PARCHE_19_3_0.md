# Parche 19.3.0 — Ranking del equipo (incluye todo el 19.2.1, el 19.2.0 y el 19.1.4)

## Nuevo
- **Pestaña «Equipo» en el portal del agente.** Tabla con todos los agentes de la campaña (con nombres, por transparencia): lugar, tickets **atendidos**, **cerrados** y **pendientes** (en espera o escalados). Su fila sale resaltada. Selector **Hoy / Semana / Mes** y se actualiza sola cada 20 s.
- **Panel «Ranking del equipo» en Conekta → Tickets en vivo** (supervisión), mismos datos y selector, se actualiza cada 15 s.
- Un ticket cuenta como atendido desde que el agente lo toma en «Mis tickets»; si lo retoma sigue siendo uno. Hoy = día en curso; Semana = de lunes a hoy; Mes = del día 1 a hoy. Empates comparten lugar.
- Endpoints: `GET /api/auxiliares/equipo` (agente) y `GET /api/auxiliares/{camp}/tickets/ranking` (supervisor/Dirección).
- Sin SQL ni tablas nuevas: lee los tickets que ya registra Auxiliares.

## Incluye (de los parches anteriores)
Mis pendientes y Mis KPIs del agente con datos reales de la bitácora; descargas del Historial de cargas de Conekta (Jeremy, Ramsés, Mariana y Adrián); ficha de incidencias de asistencia; `GET /api/version`.

## Instalar
1. Descomprimir dentro de `backend/` sobrescribiendo (rutas relativas a `backend/`).
2. **Reiniciar el sitio / reciclar el application pool.**
3. Comprobar: `/api/version` responde `{"parche":"19.3.0",...}` y el portal del agente dice «Versión 19.3.0» al pie.

## Archivos
`app/asistencia/registro.py`, `app/asistencia/store.py`, `app/routers/asistencia.py`, `app/routers/auxiliares.py`, `app/routers/bitacora.py`, `app/auxiliares/pendientes.py`, `app/auxiliares/tickets.py`, `app/data/pendientes_export.py`, `app/data/pipeline.py`, `app/frontend/dashboard.html`, `app/frontend/auxiliares.html`, `tests/test_parche_19_0_5.py`, `tests/test_parche_19_1_4.py`, `tests/test_parche_19_2_0.py`, `tests/test_parche_19_3_0.py`.

## Marcha atrás
Reponer los archivos del 19.1.3 y borrar `app/auxiliares/pendientes.py` y los tests `test_parche_19_2_0.py` y `test_parche_19_3_0.py`.
