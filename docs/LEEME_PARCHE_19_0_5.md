# Parche 19.0.5 · Guardia en casa = Home office programado, corrección de incidencias para supervisores y pendientes oficiales de la bitácora

Se instala **encima del 19.0.4**. Copiar `app/` y `tests/` sobre `backend/` y reiniciar el servicio. No crea tablas ni pide SQL.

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
- **Ahora:** la capa de tickets de Conekta se ignora y los tickets, y por tanto los Pendientes, salen solo de `Bitacora_Conekta_2026.xlsx`. **No se borra nada**: los lotes siguen en la base. KPIs, calidad, altas y retros cargados al dash **no cambian**.
- Para regresar la capa como estaba: variable de entorno `BITACORA_TICKETS_DE_LA_BITACORA=0` y reiniciar.
- Después de instalar, Pendientes debe coincidir con «En Espera» de la bitácora (hoy 200).
- Quedó sin uso la carga de «Tickets» desde el dash para Conekta: se acepta pero ya no cambia las cifras.

## Cómo probar
1. `pytest tests/`: debe pasar todo (en desarrollo: 665 pasan, 10 se omiten).
2. Programar una guardia en casa (G) para un sábado a un agente que no tenga Home programado: ese día entra como Home office sin error.
3. Pendientes de Conekta = «En Espera» de la bitácora.
4. Entrar como supervisor, Liderazgo y administración, tocar un día pasado propio y pedir la corrección. Entrar como Dirección: aparece en avisos; aprobarla deja el día en Asistencia.

## Marcha atrás
Reponer `app/bitacora/overlay.py`, `app/routers/auxiliares.py`, `app/routers/vacaciones.py`, `app/notify/asistencia.py` y `app/frontend/dashboard.html` del 19.0.4. Las solicitudes ya guardadas (`lider.correcciones.json`) las ignora el 19.0.4.

## Archivos
Modificados: `app/bitacora/overlay.py`, `app/routers/auxiliares.py`, `app/routers/vacaciones.py`, `app/notify/asistencia.py`, `app/frontend/dashboard.html`. Nuevo: `tests/test_parche_19_0_5.py`; cambia `tests/conftest.py`.
