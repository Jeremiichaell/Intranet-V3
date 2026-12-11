# Parche 19.1.1

Se instala sobre el 19.1.0. **No hay tablas nuevas ni SQL.** Son 6 archivos.

## Turnos de madrugada: la checada de las 6 am es la salida de anoche
- Caso: turno 22:00–06:00. Entra el jueves 10 a las 22:00 y sale el viernes 11 a las 06:00. El dash tomaba la checada de las 06:00 como una **asistencia nueva del 11**, además de la del 10 (y luego la del 11 a las 22:00).
- La regla de madrugada ya existía, pero solo funcionaba si la entrada de anoche ya estaba en los días cerrados del caché. Si todavía no estaba, la de las 06:00 se quedaba como entrada del día nuevo.
- Ahora, si el turno de ayer cruza la medianoche y el de hoy también empieza de noche, la checada anterior a las 09:00 (fin del turno + 3 h) es **salida del turno de anoche** y no abre asistencia del día nuevo, esté o no la entrada de anoche en el caché. Aplica a los días ya cerrados y a hoy.
- Resultado: una sola asistencia por turno (la del día en que entra); la del 11 aparece cuando checa a las 22:00 del 11.
- Con horario de mañana (por ejemplo 09:00) una checada a las 06:00 sigue siendo entrada.
- Se calcula al leer: **corrige también los días anteriores** sin tocar datos.

## Registrar la jornada extemporánea de días ya pasados
- Antes la jornada extemporánea (ej. 22:00–06:00) solo se podía programar de hoy en adelante. Si no se programaba, el sistema medía al agente con el horario de su plantilla (de día) y tomaba la checada de las 6 am como una entrada nueva.
- Ahora se puede registrar **hasta 14 días atrás** (agentes de campaña y supervisores de Liderazgo). Se hace igual que siempre: clic en el día del agente, «Horario extemporáneo», presencial, 22:00 a 06:00, y se elige la fecha del día pasado (o un rango).
- Con la jornada registrada, la entrada es la checada de las 22:00 y la de las 06:00 del día siguiente es su **salida**; la asistencia queda una por turno. Se recalcula al leer.
- **Qué registrar para Daniel:** jornada extemporánea presencial 22:00–06:00 el 9, el 10 y el 11 de diciembre. El 9 y el 10 quedan con entrada 22:00 y salida 06:02 del día siguiente; el 11 espera su entrada de las 22:00.
- Home office programado sigue siendo solo de hoy en adelante.

## Archivos (6)
- `app/routers/checadas.py`
- `app/asistencia/home.py`
- `app/asistencia/extemporaneo.py`
- `app/routers/operativo.py`
- `app/operativo/store.py`
- `tests/test_parche_19_1_0.py` (se actualiza; sigue en ese nombre)

## Marcha atrás
Reponer del 19.1.0 esos archivos.
