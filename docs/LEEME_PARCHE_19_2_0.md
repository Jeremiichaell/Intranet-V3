# Parche 19.2.0

Se instala encima del 19.1.3 (o del 19.1.4: trae sus mismos archivos, así que se puede copiar encima sin problema).

## Qué trae

### 1. Cuadro de incidencias de asistencia (lo que era el 19.1.4)
- El home de un agente se mide contra su horario y puede salir como **retardo**. Los supervisores en modo operativo y las guardias de fin de semana siguen sin retardo.
- La ficha del día conserva el cuadro normal (hora de entrada y salida) y suma dos líneas: **«Incidencia cambiada»** («Cambiada a mano por Nombre Apellido · día y hora») y **«Según la checada»** (qué habría salido sin el cambio a mano).
- Se quedan los botones «Cambiar incidencia» y «Salida anticipada».
- El nombre de quien cambió se guarda desde su sesión. Los cambios hechos antes de instalar salen como «el supervisor».

### 2. Portal del agente: «Mis pendientes» y «Mis KPIs» (OCULTOS)
- Interruptor dentro de «Mis tickets» (Registro / Pendientes): el agente marca cada ticket como Cerrado, Sigue en espera o Escalado, con comentario obligatorio.
- Pestaña **Mis KPIs** con anillos (Calidad, CSAT, 1ª respuesta, Respuesta final), selector Hoy / Semana / Mes (abre en Hoy), contadores Pendientes al día / Cerrados / Siguen escalados y, en cada ficha «Ver más»: lo que suma o resta al promedio de Conekta, promedio del equipo, mejor mes, mes más bajo y «Qué trabajar».
- **Todo esto trabaja con datos de EJEMPLO y no guarda nada.** Por eso queda **oculto**: los agentes no lo ven. Se ve solo entrando a `/auxiliares?nuevo=1` (se recuerda durante la sesión del navegador). Es para enseñarlo, no para operar.
- Falta conectarlo a la bitácora (pendientes reales, guardar lo que marca el agente, KPIs reales y descargable en el Historial de cargas). Cuando esté listo, se quita el interruptor en un parche siguiente.

## Archivos (rutas desde `backend/`)
- `app/asistencia/registro.py`
- `app/asistencia/store.py`
- `app/routers/asistencia.py`
- `app/frontend/dashboard.html`
- `app/frontend/auxiliares.html`
- `tests/test_parche_19_1_4.py`
- `tests/test_parche_19_2_0.py`

No hay tablas nuevas ni cambios de base de datos.

## Marcha atrás
Reponer los archivos del 19.1.3 (`registro.py`, `store.py`, `routers/asistencia.py`, `dashboard.html`, `auxiliares.html`) y borrar `tests/test_parche_19_1_4.py` y `tests/test_parche_19_2_0.py`.

## Para validar
1. Abrir el portal de un agente normal: se ve igual que antes (sin switch de pendientes ni pestaña Mis KPIs).
2. Abrir `/auxiliares?nuevo=1`: aparecen el switch y Mis KPIs, con la leyenda «Datos de ejemplo».
3. En el dash de asistencia, abrir la ficha de un día con retardo o con incidencia cambiada a mano: se ven «Incidencia cambiada» y «Según la checada».
4. Poner un home a un agente después de su hora: sale retardo.
