# Parche 19.0.8 · «Regresar» en el panel de facturas (consulta sin tipificar)

Se instala **encima del 19.0.7**. Copiar `app/` y `tests/` sobre `backend/` y reiniciar el servicio. No crea tablas ni pide SQL.

## Qué resuelve
Al buscar una factura (ejecutivos de IR y Janet) quedaba «Trabajando» y **obligaba a tipificar** para salir, aunque solo estuvieran consultando.

## Qué cambia
- Nuevo botón **«Regresar»** (junto a «Guardar», y también cuando la factura no se encuentra): cierra la factura **sin pedir tipificación**. El ejecutivo vuelve a «En línea».
- Ese tiempo se guarda como **consulta**: mientras no haya una acción (tipificación), solo cuenta como consulta.
  - **Janet:** queda en su récord de actividades como Operativa con estatus «Consulta» (aparece en su bitácora descargable).
  - **Ejecutivos:** se guarda en la factura y sale en la bitácora de facturas, en una hoja nueva **«Consultas»** (quién, desde/hasta, factura, minutos).
- La factura **no recibe un movimiento nuevo**: su historial y su estatus no cambian. En la ficha se ve «N consultas sin tipificar (última de …)».
- Si alguien busca **otra factura** teniendo una abierta sin tipificar, la anterior queda como consulta (antes se perdía ese tiempo). Si vuelve a buscar la **misma**, el reloj sigue donde iba.

## Marcha atrás
Reponer del 19.0.7: `app/facturas/motor.py`, `app/routers/facturas.py`, `app/routers/operativo.py`, `app/operativo/facturas.py`, `app/frontend/operativo.html`, `app/frontend/auxiliares.html` y `tests/test_facturas_motor.py`; borrar `tests/test_parche_19_0_8.py`.

## Archivos
`app/facturas/motor.py`, `app/routers/facturas.py`, `app/routers/operativo.py`, `app/operativo/facturas.py`, `app/frontend/operativo.html`, `app/frontend/auxiliares.html`, `tests/test_facturas_motor.py`, `tests/test_parche_19_0_8.py` (nuevo).
