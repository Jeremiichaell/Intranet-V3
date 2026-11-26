# Parche 18.29 · Corrección: «Mi día» vacío en la pantalla del agente en Home office

Se instala **encima del 18.28**. Copiar la carpeta `app/` sobre `backend/` (solo cambia un archivo) y recargar. **No hay que reiniciar el servicio** (el HTML se lee en cada petición), **no crea tablas y no pide SQL.**

## Qué pasaba
En Auxiliares, un agente en **Home office con la jornada abierta** veía el círculo, «En línea» y el cronómetro, pero **«Mi día» vacío** (sin línea de tiempo, sin disponibilidad, sin «Movimientos de hoy»). Con Site no pasaba.

## Causa
En `app/frontend/auxiliares.html`, dentro de `pinta()`, la línea del tope de comida/personal declaraba `var ... AV=LI.aviso||3`. Ese `AV` tenía el mismo nombre que la variable global de los avisos push (`var AV={activo:...}`), así que en `pinta()` la tapaba y valía `undefined` salvo en Comida o Personal. Al armar el texto de Home con jornada abierta se leía `AV.activo` y lanzaba `TypeError`, y se cortaba el pintado justo antes de «Mi día».

## Corrección
La variable local se renombró a `avl` (dos líneas). Ya no tapa a `AV`. Efecto secundario corregido: en Comida o Personal el texto de avisos usaba el valor equivocado.

## Archivos
Modificado: `app/frontend/auxiliares.html`. Nuevo: `docs/LEEME_PARCHE_18_29.md`.

## Cómo probar tras instalar
1. Entrar como agente en Home office con la jornada abierta y **recargar con Ctrl+F5** (el navegador puede conservar el archivo anterior).
2. «Mi día» debe mostrar la línea de tiempo, la disponibilidad y los movimientos de hoy.
3. Cambiar a Comida o Personal y volver a «En línea»: sin errores en la consola (F12).

## Marcha atrás
Reponer `app/frontend/auxiliares.html` del 18.28.
