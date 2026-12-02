# Parche 19.0.1 · Desayuno repartible, «Cambiar incidencia» en Asistencia, menús con zoom y barra de Asistencia

Se instala **encima del 19.0**. Copiar las carpetas `app/` y `tests/` sobre `backend/` y reiniciar el servicio. **No toca la base y no pide SQL.**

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

## Archivos
Modificados: `app/auxiliares/store.py`, `app/auxiliares/limites.py`, `app/frontend/auxiliares.html`, `app/frontend/dashboard.html` (texto de ayuda del Desayuno, «Cambiar incidencia», menús y barra de Asistencia), `tests/test_auxiliares_desayuno.py`.

## Cómo probar tras instalar
1. `pytest tests/test_auxiliares_desayuno.py` (6 pruebas).
2. Perfil de un agente que entra antes de las 11:00: «Desayuno» → «En línea» → «Desayuno» otra vez: debe entrar de nuevo y mostrar los minutos que le quedan. Recargar con Ctrl+F5 si el navegador conserva la pantalla vieja.

## Marcha atrás
Reponer los cuatro archivos de la aplicación del 19.0.

## Aparte (no se instala)
`Bitacora_Conekta_2026_compatible.xlsx`: la bitácora sin fórmulas de Excel 365 (`FILTER`, `UNIQUE`, `MAXIFS`), sin recálculo forzado al abrir y con rangos acotados en `Agentes`. Subirla a SharePoint en lugar de la actual si en Windows no abre.
