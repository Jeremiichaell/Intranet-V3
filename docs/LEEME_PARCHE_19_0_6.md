# Parche 19.0.6 · Modo operativo de supervisores (primera parte)

Se instala **encima del 19.0.5**. Copiar `app/` y `tests/` sobre `backend/` y reiniciar el servicio. No crea tablas ni pide SQL: guarda en `operativo_supervisores.json` dentro de la carpeta de datos de Asistencia (`ASISTENCIA_DATA_DIR`).

## 1 · Interruptor «Supervisión / Modo operativo»
- En el dash, junto al logo, los **Supervisores y Dirección** ven el interruptor. «Supervisión» es el panel de siempre; «Modo operativo» abre la pantalla del supervisor como agente.

## 2 · Pantalla de modo operativo (`/operativo`)
- Mismo diseño que la pantalla de Auxiliares del agente, pero sin comida, personal ni demás auxiliares: el estado es solo **Conectado** (con su cronómetro) y se cierra con «Registrar mi salida».
- Pestaña **Registrar actividad**: tipo (Factura, Generación de reporte, Folio, Revisión con el equipo, Otro), factura o folio opcional, **hora de inicio y de fin** y **comentario obligatorio**. La actividad no puede empezar en el futuro ni terminar antes de empezar. Se puede quitar una actividad del día.
- Cada quien ve y registra solo lo suyo. Un agente no entra.

## Qué falta (siguientes partes)
- Home office programado para supervisores y las horas en home antes o después de la jornada presencial (con programado contra real).
- Que lo conectado y las actividades aparezcan como bloque «Home» en Asistencia, sumado al checador.
- Verificación con rostro y ubicación al entrar desde casa.

## Cómo probar
1. `pytest tests/`: debe pasar todo.
2. Entrar como Supervisor: el interruptor aparece junto al logo. Pulsar «Modo operativo», «Conectarme», registrar una actividad con comentario y ver que queda en «Actividades de hoy». Recargar: se conserva.
3. Sin comentario o con la hora de fin antes de la de inicio, la pantalla avisa y no guarda.

## Marcha atrás
Reponer `app/main.py` y `app/frontend/dashboard.html` del 19.0.5 y borrar `app/operativo/`, `app/routers/operativo.py` y `app/frontend/operativo.html`.

## Archivos
Nuevos: `app/operativo/__init__.py`, `app/operativo/store.py`, `app/routers/operativo.py`, `app/frontend/operativo.html`, `tests/test_parche_19_0_6.py`. Modificados: `app/main.py`, `app/frontend/dashboard.html`.
