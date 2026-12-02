# Parche 19.0.1 · Desayuno: 15 minutos repartibles (ya no se bloquea tras el primer toque)

Se instala **encima del 19.0**. Copiar las carpetas `app/` y `tests/` sobre `backend/` y reiniciar el servicio. **No toca la base y no pide SQL.**

## Qué corrige
En el 19.0 el Desayuno se podía usar **una sola vez al día**: al volver a «En línea» el botón quedaba deshabilitado («Ya lo usaste hoy») aunque solo hubiera durado unos segundos. Un toque de prueba o por error gastaba el desayuno de todo el día, y el botón ya no respondía.

Ahora el desayuno es de **15 minutos al día, en uno o varios tramos** (variable `AUXILIARES_LIM_DESAYUNO`, 15 por defecto):
- Puede volver a «Desayuno» mientras no haya sumado sus 15 minutos; el reloj y el aviso a los 3 minutos cuentan lo acumulado del día.
- Al sumar los 15 minutos el botón se bloquea («Ya usaste tus 15 min») y el servidor lo rechaza (409).
- Quien entra a las 11:00 o después sigue sin tener desayuno. La **Comida** no cambia (una vez al día).

## Archivos
Modificados: `app/auxiliares/store.py`, `app/auxiliares/limites.py`, `app/frontend/auxiliares.html`, `app/frontend/dashboard.html` (solo el texto de ayuda), `tests/test_auxiliares_desayuno.py`.

## Cómo probar tras instalar
1. `pytest tests/test_auxiliares_desayuno.py` (6 pruebas).
2. Perfil de un agente que entra antes de las 11:00: «Desayuno» → «En línea» → «Desayuno» otra vez: debe entrar de nuevo y mostrar los minutos que le quedan. Recargar con Ctrl+F5 si el navegador conserva la pantalla vieja.

## Marcha atrás
Reponer los cuatro archivos de la aplicación del 19.0.
