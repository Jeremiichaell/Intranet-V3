# Parche 19.1.2

Se instala sobre el 19.1.1. **No hay tablas nuevas ni SQL.** Son 3 archivos.

## «A todo el equipo» ya no toca a quien está dada de baja
- Antes, al poner descanso (o vacaciones, falta, etc.) «a todo el equipo», la captura incluía a **todas** las personas de la lista, también a quienes ya se habían dado de baja (ej. Rodrigo Contreras Bazán, en Liderazgo y administración), y su nombre volvía a llenarse con descansos. Pasaba en todas las campañas.
- Ahora, en una captura masiva (más de una persona) se **salta a quien ya tiene BAJA** ese día o uno anterior: la baja sigue hasta que alguien la quite. Lo hace el servidor (aplica a todas las campañas) y también la pantalla, que ya no los manda.
- Lo individual no cambia: si se elige a una persona de baja a mano, se puede capturar.
- **Lo que ya quedó mal capturado** (descansos que se le pusieron a una persona dada de baja) no se borra solo: hay que quitarlo a mano o decirme el nombre y el rango para limpiarlo.
- Para que funcione, la baja debe estar registrada como **BAJA** en el dash (desde la fecha de baja). Quien se dio de baja sin ese registro seguirá apareciendo.

## Archivos (3)
- `app/asistencia/store.py`
- `app/frontend/dashboard.html`
- `tests/test_parche_19_1_2.py` (nuevo)

## Marcha atrás
Reponer del 19.1.1 `store.py` y `dashboard.html`, y borrar `tests/test_parche_19_1_2.py`.
