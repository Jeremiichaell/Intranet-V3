# Parche 19.1.1

Se instala sobre el 19.1.0. **No hay tablas nuevas ni SQL.** Son 2 archivos.

## Turnos de madrugada: la checada de las 6 am es la salida de anoche
- Caso: turno 22:00–06:00. Entra el jueves 10 a las 22:00 y sale el viernes 11 a las 06:00. El dash tomaba la checada de las 06:00 como una **asistencia nueva del 11**, además de la del 10 (y luego la del 11 a las 22:00).
- La regla de madrugada ya existía, pero solo funcionaba si la entrada de anoche ya estaba en los días cerrados del caché. Si todavía no estaba, la de las 06:00 se quedaba como entrada del día nuevo.
- Ahora, si el turno de ayer cruza la medianoche y el de hoy también empieza de noche, la checada anterior a las 09:00 (fin del turno + 3 h) es **salida del turno de anoche** y no abre asistencia del día nuevo, esté o no la entrada de anoche en el caché. Aplica a los días ya cerrados y a hoy.
- Resultado: una sola asistencia por turno (la del día en que entra); la del 11 aparece cuando checa a las 22:00 del 11.
- Con horario de mañana (por ejemplo 09:00) una checada a las 06:00 sigue siendo entrada.
- Se calcula al leer: **corrige también los días anteriores** sin tocar datos.

## Archivos (2)
- `app/routers/checadas.py`
- `tests/test_parche_19_1_0.py` (se actualiza; sigue en ese nombre)

## Marcha atrás
Reponer del 19.1.0 esos dos archivos.
