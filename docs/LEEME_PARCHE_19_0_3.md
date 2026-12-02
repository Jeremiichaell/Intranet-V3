# Parche 19.0.3 · la carga de tickets ya no cierra los «En Espera» y la base acepta el Desayuno

Se instala **encima del 19.0.2**. Copiar `app/` y `tests/` sobre `backend/` y reiniciar el servicio. Además hay **un SQL que corre TI** (`10_aux_evento_estados.sql`, como `guardias_owner`).
Incluye también los archivos del 19.0.2 (por si alguno no quedó): es seguro sobrescribirlos.

## 1 · Pendientes: la capa de cargas respeta «sin cierre si no está Resuelto»
Causa (la encontró Ángel): `overlay.fila_ticket` ponía «Fecha de Cierre» a todo ticket cargado desde el dash. La regla nueva solo vivía en `normaliza_tickets`, así que los «En Espera»
del lote 64 (con fecha de última actualización) contaban como cerrados: diciembre daba 160 en vez de 186.
Ahora `fila_ticket` aplica la misma regla: la fecha/hora de cierre solo existe si el estatus es **Resuelto**. En «En Espera» y «Escalado» esa fecha sigue sirviendo como Fecha Fin
(para «Respuesta final minutos»), pero el ticket queda pendiente. Lo guardado en `dash_lote` no se toca: el cambio es al armar la fila.
Resultado esperado tras reiniciar: diciembre 186 (39 del mes + 147 arrastrados) y noviembre 147, igual con o sin la capa.

## 2 · Desayuno: restricciones CHECK de `aux_evento`
La base tenía `aux_evento_estado_check` con 8 estados (`on, com, per, ret, cap, reu, rh, tec`). El código usa 11: faltaban **`des`** (Desayuno), **`tkt`** (Con ticket) y **`fac`** (Trabajando).
`10_aux_evento_estados.sql` borra y vuelve a crear los dos CHECK (`estado` con los 11, `modo` igual que antes). No toca filas; se puede repetir. Trae PostgreSQL activo y SQL Server / MySQL comentados.
Después de correrlo no hace falta reiniciar. Verificación incluida en el propio script (`pg_get_constraintdef`).
Mientras no se corra, «Con ticket» y «Trabajando» también fallarían en esa base.

## 3 · Para que no se repita
- El modelo `Evento` ahora **declara** los dos CHECK con `ESTADOS` y `MODOS`: SQLite también los hace cumplir (antes no los veía).
- `tests/test_parche_19_0_3.py`: inserta cada estado de `ESTADOS` contra esos CHECK y compara el SQL de producción con la lista del código; si alguien agrega un estado sin actualizar el SQL, falla.
  No sustituye una prueba contra PostgreSQL real (no hay PostgreSQL en la copia de desarrollo): lo que sí cubre es que la lista del script y la del código nunca se desalineen.

## 3b · Asistencia: el cuadro «Cambiar incidencia» ya no se cierra solo
Se cerraba al escribir en «Motivo» (hasta con un punto) y al elegir una incidencia (Descanso, Vacación urgente…). Causa: el cierre automático escuchaba cualquier `scroll` (en captura, incluido el
desplazamiento interno del propio campo de texto) y cualquier `resize` (teclado en pantalla, barras del navegador). Ahora ignora los scroll que vienen del propio cuadro o de sus menús, y solo
cierra con `resize` si cambia el ancho. Mover la página de fondo sigue cerrándolo. Cambio en `dashboard.html`.

## 3c · Asistencia: nueva incidencia «Baja» (ya no está en el proyecto)
En «Cambiar incidencia» aparece **Baja (ya no está en el proyecto)** (código `BAJA`). Se registra por persona, con la fecha de inicio y «Hasta» (al elegirla se pone el máximo, 61 días; se puede acortar).
Es decisión del supervisor (las checadas no la cambian), no cuenta como falta, asistencia ni capacidad; sale gris con «BAJA» en la semana, en la leyenda, en el Excel de asistencia y en el correo de aviso.
Archivos: `dashboard.html`, `app/asistencia/{store,registro,export,parser}.py`, `app/notify/asistencia.py`, `app/routers/{asistencia,checadas,campanas}.py`, `app/asistencia/permisos.py`, `tests/test_campanas.py`. No hay cambios en la base: el código se guarda en el mismo archivo de incidencias.

## 3d · Liderazgo y administración visible para los Supervisores
- El Supervisor ve «Liderazgo y administración» (en Áreas) **solo con la pestaña Asistencia**. KPIs, Equipo, Headcount y En vivo siguen siendo de Dirección.
- Ve a todo el equipo, pero **solo puede dar clic en sus propios días** (cada quien se reconoce por su correo de alta en Liderazgo, o por su nombre completo si no tiene correo). Ahí aparece **Solicitar vacaciones** (con «Hasta»); se exigen los 14 días naturales de anticipación, se avisa por correo igual que siempre y, al guardar, sale el icono para **imprimir el formato de RH**. Si ya hay vacaciones ese día, el clic abre el mismo cuadro con el icono de imprimir.
- No puede cambiar incidencias (ni las suyas ni las de nadie), ni cargar archivos, ni descargar el histórico. El servidor lo exige: en `/api/asistencia/lider/incidencia` solo acepta código **V**, una sola persona y que sea la de la sesión; Dirección no cambia.
- `GET /api/campanas/lideres` al Supervisor le entrega solo lo mínimo (nombre, apellidos, número, horario y cuál es él): sin correos, retros ni conexión.
- Si alguien no aparece como suyo en Liderazgo (sin correo ni nombre que coincida), no ve celdas para solicitar: hay que darle de alta su correo en Liderazgo.

## 3e · Formato de RH: apellido paterno, materno y nombres
El formato imprimía todo el nombre en «Nombre(s)». Ahora se reparte: apellido paterno, materno y nombres. Para Liderazgo se usan los apellidos capturados en su alta; donde no existan (por ejemplo, la hoja Agentes de Conekta), se reparten del nombre tal como lo trae el dashboard (paterno, materno, nombres), cuidando apellidos compuestos con De, De la, Del, San, Santa… Con un solo apellido (dos palabras) queda paterno y nombres. La firma sigue saliendo con el nombre completo («nombres, paterno, materno»). La revisión final del nombre sigue siendo a mano si es un caso raro.

## 3f · Botones naranja de Producción y Equipo con texto blanco sobre fondo claro
«Configurar producción», «Cargar datos», «Subir archivo», «Descargar layout» y los botones principales de Equipo (`.pri`) se veían como botón claro con letras blancas. El cristal general los pisaba; ahora se quedan naranjas con texto blanco, también al pasar el cursor. Solo CSS en `dashboard.html`.

## 3g · El agente puede pedir que le revisen un día de su récord
- En **Mi récord** (perfil del agente), al tocar un día que ya pasó (hasta 45 días atrás) aparece **«Pedir que revisen este día»**: elige qué le corresponde (asistencia, falta justificada, incapacidad, descanso o «solo que lo revisen») y cuenta qué pasó (obligatorio). Puede retirar la solicitud mientras esté pendiente. Máximo 5 pendientes y una por día. Las vacaciones siguen con su flujo propio.
- La solicitud llega al **supervisor de su campaña** (y a Dirección) en la misma bandeja y campana de las vacaciones: **Aprobar** (se pone lo que pidió el agente), **Corregir…** (elige él la incidencia correcta y una nota) o **Rechazar** (con motivo). Aprobar y corregir escriben en Asistencia; el agente ve la respuesta y el motivo en su pantalla en menos de 30 s.
- **Correo a Ramsés y a Jeremy** (`mailer.notify_recipients()`) cuando el agente la pide y cuando el supervisor la aprueba, corrige o rechaza.
- Se guarda en `data/asistencia/<campaña>.correcciones.json` (sin tablas ni SQL). Endpoints nuevos: `/api/agente/correcciones` (GET/POST, `/{id}/cancelar`) y `/api/correcciones/{campaña}/{id}/resolver|rechazar`; `/api/vacaciones/avisos` trae además `correcciones`.

## 3h · Ajustes de Asistencia y bitácora
- **Cambiar incidencia:** un scroll ligero de la página ya no cierra el cuadro; se queda pegado a su celda (se reposiciona). Solo se cierra con clic fuera, Escape o al cambiar el ancho de la ventana.
- **Retros de asistencia:** se quitó la pestaña «Quitadas»; quedan Pendientes e Historial.
- **KPIs Diarios:** el promedio por asesor y por día de «1er contacto en segundos» y «Respuesta final minutos» (de Tickets Diarios) ya existía desde el 18.29; ahora el día que se usa es el de **Fecha inicio** (cuando el ticket la trae), no el de recepción/asignación. `app/data/pipeline.py`.

- **Bajas en Equipo:** el filtro y las tarjetas de «Bajas» (y las personas dadas de baja) solo las ve Dirección (Ramsés y Jeremy). El servidor ya no las envía a Supervisores (`/api/campanas/{campaña}/personal`); Liderazgo ya era solo de Dirección. Las bajas programadas a futuro siguen viéndose porque la persona aún está activa.

## Archivos
Nuevos: `10_aux_evento_estados.sql` (raíz del zip), `tests/test_parche_19_0_3.py`, `app/asistencia/correcciones.py`, `app/notify/correcciones.py`.
Además modificado: `app/routers/vacaciones.py`, `app/data/pipeline.py`, `app/routers/campanas.py`.
Modificados: `app/bitacora/overlay.py`, `app/auxiliares/store.py`, `app/asistencia/{store,registro,export,parser}.py`, `app/notify/asistencia.py`, `app/routers/{asistencia,checadas,campanas}.py`, `app/asistencia/permisos.py`, `tests/test_campanas.py`.
Repetidos del 19.0.2: `app/routers/dashboard.py`, `app/frontend/{dashboard,auxiliares}.html`, `app/access/profiles.py`, `app/auxiliares/limites.py`, `app/data/{pendientes_export,pipeline}.py`, `tests/{test_auxiliares_desayuno,test_parche_19_0_2}.py`.

## Cómo probar
1. Correr `10_aux_evento_estados.sql` y el Desayuno de un agente de Getnet: ya no debe dar 409.
2. Reiniciar y revisar Pendientes de Conekta: diciembre 186, noviembre 147, septiembre y octubre 0; el filtro «Ver pendientes» sigue funcionando.
3. `pytest tests/` en el servidor.

## Pendiente
Revisar con Adrián Vázquez los 2,148 errores del lote 64 (`Tickets_Diarios_Plantilla (2).xlsx`): es un tema de la carga, no de este parche.

## Marcha atrás
Reponer `overlay.py` y `store.py` del 19.0.2. Los CHECK nuevos son un superconjunto de los anteriores: pueden quedarse.
