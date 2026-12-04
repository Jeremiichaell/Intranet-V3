# Parche 19.0.5 · Guardia en casa = Home office programado, corrección de incidencias para supervisores y pendientes oficiales de la bitácora

Se instala **encima del 19.0.4**. Copiar `app/` y `tests/` sobre `backend/` y reiniciar el servicio. No crea tablas. SQL opcional: `11_limpiar_capa_tickets.sql` (ver punto 3).

## 1 · Guardia en casa ya deja entrar como Home office
- **Causa:** el candado de Home office (parche 18.28) solo miraba el «Home office programado» de Asistencia. Una guardia marcada en la cuadrícula (G) era otra cosa, así que quien tenía guardia en casa y no tenía además Home programado recibía «Hoy no tienes Home office programado» y no podía entrar.
- **Ahora:** la capa de tickets de Conekta se ignora y los tickets, y por tanto los Pendientes, salen solo de `Bitacora_Conekta_2026.xlsx`. KPIs, calidad, altas y retros cargados al dash **no cambian**.
  - El botón «Cargar» de Producción (Conekta) ya no existe y el servidor rechaza cualquier carga de «tickets» (410).
  - **Borrar lo ya guardado:** ejecutar `11_limpiar_capa_tickets.sql` (raíz del zip, PostgreSQL). Respalda en `dash_lote_tickets_resp` y `dash_fila_tickets_resp`, borra solo los tickets de Conekta y trae al final cómo deshacerlo. Hacer antes el respaldo normal de la base. Con la capa ignorada el SQL no es urgente: la cifra ya sale de la bitácora; el SQL solo limpia lo guardado.
  - Para regresar todo como estaba (capa y botón de carga): `BITACORA_TICKETS_DE_LA_BITACORA=0` y reiniciar.
- Después de instalar, Pendientes debe coincidir con «En Espera» de la bitácora que lee el servidor (con la de hoy: 199). Ojo: el servidor lee la copia de **SharePoint**; si esa es una versión vieja, la cifra será la de esa versión.

## Cómo probar
1. `pytest tests/`: debe pasar todo (en desarrollo: 665 pasan, 10 se omiten).
2. Programar una guardia en casa (G) para un sábado a un agente que no tenga Home programado: ese día entra como Home office sin error.
3. Pendientes de Conekta = «En Espera» de la bitácora.
4. Entrar como supervisor, Liderazgo y administración, tocar un día pasado propio y pedir la corrección. Entrar como Dirección: aparece en avisos; aprobarla deja el día en Asistencia.

## Marcha atrás
Reponer `app/bitacora/overlay.py`, `app/routers/bitacora.py`, `app/routers/auxiliares.py`, `app/routers/vacaciones.py`, `app/notify/asistencia.py` y `app/frontend/dashboard.html` del 19.0.4. Las solicitudes ya guardadas (`lider.correcciones.json`) las ignora el 19.0.4.

## Archivos
Modificados: `app/bitacora/overlay.py`, `app/routers/bitacora.py`, `app/routers/auxiliares.py`, `app/routers/vacaciones.py`, `app/notify/asistencia.py`, `app/frontend/dashboard.html`. Nuevo: `tests/test_parche_19_0_5.py`; cambia `tests/conftest.py`.
