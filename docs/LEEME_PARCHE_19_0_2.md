# Parche 19.0.2 · Desayuno repartible, Asistencia, pendientes «En Espera», acceso de Alan

Se instala **encima del 19.0.1** (también sirve sobre el 19.0: el zip trae los archivos del 19.0.1 completos). Copiar las carpetas `app/` y `tests/` sobre `backend/` y reiniciar el servicio. **No toca la base y no pide SQL.**

## Qué corrige
### 1 · Desayuno: 15 minutos repartibles
En el 19.0 el Desayuno se podía usar **una sola vez al día**: al volver a «En línea» el botón quedaba deshabilitado («Ya lo usaste hoy») aunque solo hubiera durado unos segundos. Un toque de prueba o por error gastaba el desayuno de todo el día, y el botón ya no respondía.

Ahora el desayuno es de **15 minutos al día, en uno o varios tramos** (variable `AUXILIARES_LIM_DESAYUNO`, 15 por defecto):
- Puede volver a «Desayuno» mientras no haya sumado sus 15 minutos; el reloj y el aviso a los 3 minutos cuentan lo acumulado del día.
- Al sumar los 15 minutos el botón se bloquea («Ya usaste tus 15 min») y el servidor lo rechaza (409).
- Quien entra a las 11:00 o después sigue sin tener desayuno. La **Comida** no cambia (una vez al día).

### 2 · Asistencia: «Cambiar incidencia»
Al elegir una opción del desplegable (por ejemplo, Vacación urgente) se cerraba todo el diálogo y no se podía guardar. El menú del desplegable vive en `<body>` y el cierre «al hacer clic fuera» lo contaba como fuera. Ahora lo ignora. La lista de incidencias depende del día (no es un error): las guardias solo salen en sábado y domingo, y «Asistencia/Retardo (puesto a mano)» solo en hoy o días pasados.

### 3 · Menús desplegables de todo el dashboard
Con el zoom 0.8 que trae el dashboard, el menú salía corrido hacia arriba y a la izquierda, lejos de su botón. Ahora cuenta el zoom y sale pegado a su botón.

### 4 · Barra de Asistencia
Se quitaron el selector de mes («Diciembre 2026») y el botón «Home office programado». El código sigue en el archivo; solo no se pintan. Con esto el supervisor ya no programa Home office desde esa pantalla.

### 5 · Pendientes y tiempos de la bitácora (`app/data/pipeline.py`)
- Un ticket **sin «Fecha inicio»** (asignado, nadie lo ha empezado) ya cuenta: usa el día de su «Fecha Asignacion» como recepción. Antes no caía en ningún mes y los pendientes del dash quedaban por debajo de los «En Espera» del Excel (con la bitácora del 2-dic: diciembre pasa de no existir a 186 pendientes).
- Un ticket **«En Espera» con «Fecha Fin» sigue pendiente**: esa fecha es el último toque del ejecutivo, no un cierre. Solo se cierra al cambiar el estatus a «Resuelto».
- «Respuesta final minutos» **sí se calcula** en los «En Espera» (se mide hasta el último toque).
- **Meses ya terminados** (septiembre, octubre, noviembre…) muestran como pendiente solo lo que **sigue abierto hoy**. Un ticket recibido en octubre y cerrado en noviembre ya no aparece como pendiente de octubre. El mes en curso y las vistas por día siguen siendo la foto de ese día.
- **Filtro nuevo en la pestaña Pendientes (Conekta):** «Ver pendientes» con tres opciones: *Según el periodo elegido* (lo de siempre), *Todos los pendientes (de cualquier mes)* y *Asignados en <mes>* (por «Fecha de Llegada del Ticket»). Solo cuentan los que siguen abiertos hoy. El botón de Excel baja lo que se ve. Los datos salen de `pendientes_por_asignacion` en `period_data.json` (lo genera el pipeline) y el Excel acepta `?asig=todos|AAAA-MM&actual=1`.

### 6 · Acceso
`alan.jimenez@grupocsi.com` entra con perfil **Dirección** (`app/access/profiles.py`). Ojo: el acceso tiene dos capas. TI debe agregarlo también al grupo de seguridad «Dashboard Inovitz - Acceso» de Entra ID; sin eso no llega a la aplicación. Las funciones que se limitan a Ramsés y Jeremy (crear campañas, capturar en Administración, retros de líderes) siguen en sus listas (`CAMPANAS_ADMINS`, `ADMIN_CAPTURA_QUIENES`, `RETROS_LIDER_QUIENES`); si Alan las necesita, se agrega su correo ahí.

## Archivos
Modificados: `app/auxiliares/store.py`, `app/auxiliares/limites.py`, `app/frontend/auxiliares.html`, `app/frontend/dashboard.html` (texto de ayuda del Desayuno, «Cambiar incidencia», menús y barra de Asistencia), `app/access/profiles.py`, `app/data/pipeline.py`, `app/data/pendientes_export.py`, `app/routers/dashboard.py`, `tests/test_auxiliares_desayuno.py`, `tests/test_parche_19_0_2.py` (nuevo).

## Cómo probar tras instalar
1. `pytest tests/test_auxiliares_desayuno.py` (6 pruebas).
2. Perfil de un agente que entra antes de las 11:00: «Desayuno» → «En línea» → «Desayuno» otra vez: debe entrar de nuevo y mostrar los minutos que le quedan. Recargar con Ctrl+F5 si el navegador conserva la pantalla vieja.

## Marcha atrás
Reponer los archivos de la versión anterior (19.0.1, o 19.0).

## Aparte (no se instala)
`Bitacora_Conekta_2026_corregida.xlsx`: la bitácora sin fórmulas de Excel 365 (`FILTER`, `UNIQUE`, `MAXIFS`), sin recálculo forzado al abrir, con rangos acotados en `Agentes`, y con «Fecha de cierre» y «Hora de cierre» llenándose solo cuando el estatus es «Resuelto». Subirla a SharePoint en lugar de la actual.
