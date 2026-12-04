# Parche 19.0.4 · Auxiliares: detalle por agente con el tiempo de cada auxiliar y «% en línea» con semáforo

Se instala **encima del 19.0.3**. Copiar `app/` sobre `backend/` y reiniciar el servicio. Es solo de pantalla: **no hay SQL, ni tablas, ni cambios de servidor** (un único archivo, `app/frontend/dashboard.html`).

## 1 · Dashboard · Auxiliares · «Detalle por agente» (todas las campañas)
El cambio vale para el panel de Auxiliares de **todas las campañas** (Conekta y las demás), porque comparten la misma pantalla.
- Se quitó la columna «Distribución» (las barras).
- Ahora hay una columna por cada auxiliar que el equipo usó en el periodo (Comida, Desayuno, Personal, Retro supervisor, Capacitación, Reunión, RH, Problemas técnicos y Trabajando). Las que nadie usó no aparecen.
- Columna nueva «Total auxiliares» (todo el tiempo fuera de línea del agente). La fila «Equipo» suma cada columna. El Desayuno antes no se veía en la tabla.

## 2 · «% en línea» sin comida ni desayuno y con semáforo
- La comida y el desayuno son tiempo de derecho del agente: ya **no cuentan** en la base del porcentaje (En línea ÷ todo el tiempo menos comida y desayuno).
- Aplica en la tabla, la fila Equipo, el KPI «Disponibilidad del equipo / del mes», el ranking «Disponibilidad por agente» y la gráfica «Disponibilidad por día» (vista Mes). El «Pulso del día» (cada 15 min) no cambia.
- Semáforo: **verde** de 90 % en adelante, **amarillo** de 85 a 89 %, **rojo** por debajo de 85 % (se juzga el número que se ve, ya redondeado). El amarillo es el naranja oscuro de estatus del dash.
- El texto «Cómo leerlo» y la leyenda del KPI explican la regla.

## Cómo probar tras instalar
1. Dashboard → cualquier campaña con auxiliares → **Auxiliares** → vista **Mes** (o un día con jornadas) → «Detalle por agente»: sin barras, con una columna por auxiliar, «Total auxiliares» y «% en línea» en verde/amarillo/rojo.
2. El «% en línea» del agente coincide con el del ranking «Disponibilidad por agente» y con el KPI de arriba.
3. `pytest tests/` no cambia (no se tocó código de servidor).

## Marcha atrás
Reponer `app/frontend/dashboard.html` del 19.0.3.

## Archivo
Modificado: `app/frontend/dashboard.html`.
