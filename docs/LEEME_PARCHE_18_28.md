# Parche 18.28 · Saldos de vacaciones, Home office programado, campanita que se limpia, récord del agente igual al del supervisor, nombres sincronizados y Equipo siempre al día

Se instala **encima del 18.27**. Copiar las carpetas `app/` y `tests/` sobre `backend/` y reiniciar el servicio.
**No crea tablas, no pide SQL.** Los datos nuevos son archivos JSON junto a los de Asistencia (`data/asistencia/saldos/saldos.json`, `data/asistencia/<campaña>.home.json`).

## 1 · Días de vacaciones disponibles (archivo VACACIONES_INO.xlsx)
- Se cargó el archivo como semilla (`app/asistencia/saldos_semilla.json`, 42 empleados, corte **24-nov-2026**). Las hojas de bajas se omiten.
- **Agente:** en «Mi asistencia» ve su saldo (chip «Vacaciones disponibles: N días») y en la solicitud el aviso de cuántos le quedan. Si ya no tiene, no aparece el botón de solicitar y el servidor rechaza: «Ya no tienes días de vacaciones disponibles…». Si pide más de los que tiene: «Esa solicitud pide N días y solo te quedan M…».
- **Supervisor:** en la rejilla de Asistencia, bajo el nombre, «Vac. N d»; en la bandeja de solicitudes y en la vista previa ve el saldo del agente y cuántos días pide. Al autorizar se vuelve a revisar el saldo (no se puede autorizar si no alcanza).
- **Dirección (Headcount):** columna «Vacaciones» y tarjeta «Saldos de vacaciones» con botón para **cargar un Excel nuevo** (mismo formato). `GET/POST /api/vacaciones/saldos`, `GET /api/vacaciones/saldos/{campaña}`.
- Reglas que tomé (ajustables): cuentan solo **lunes a viernes** (`VACACIONES_DIAS_CUENTAN`, por omisión `0,1,2,3,4`); el saldo es el del archivo **menos las vacaciones tomadas después de la fecha de corte**; no se acumulan días solos; quien no está en el archivo **no se bloquea**; las vacaciones que captura directo el supervisor no se bloquean.
- Para actualizar saldos después: Headcount → cargar el Excel nuevo (la fecha de corte pasa a ser la de la carga).

## 2 · Laptops de Getnet: Comida y bloqueo solo marcaba 1 minuto
Es la misma causa que corregí en 18.27 (al bloquear, la pantalla deja de mandar latidos; el servidor cortaba el tramo a los 3 min). Con 18.27 el tramo de Comida/Personal sigue hasta 2 h. Agregué prueba de regresión (comida de 61 min con 60 sin latidos cuenta completa). **Requiere que 18.27 ya esté instalado.** Estando «En línea» el hueco sigue como «Sin conexión».

## 3 · Home office programado por el supervisor
- Dash → Asistencia de la campaña → botón **«Home office programado (N)»**: el supervisor (o Dirección) elige agentes y fechas (hoy en adelante, hasta 31 días por captura) y puede quitarlos. En la rejilla se marca con una «H». `GET/POST /api/asistencia/{campaña}/home`.
- En Auxiliares: si el agente **está programado hoy**, ya no elige modalidad: entra a Home office y el autenticador le pide **foto y ubicación** automáticamente. Si **no está programado**, solo puede entrar como Site (después de checar en el biométrico físico) y no puede entrar como Home (mensaje: «Hoy no tienes Home office programado…»). Si estando programado intenta Site sin checada, se le indica que entre como Home.
- **Importante antes de instalar:** desde que se instala, todo agente sin Home programado queda en Site. Los supervisores deben programar su Home del primer día **antes** (o ese día antes de que inicien).
- Apagar la regla: `AUXILIARES_HOME_PROGRAMADO=0`.

## 4 · Campanita de notificaciones
Ya no se queda el número fijo: abrir el panel marca todo como leído, y lo que se resuelve (una retro pendiente atendida) sale del contador. El estado «leído» se guarda en el navegador de cada usuario (se limpia a los 14 días).

## 5 · Récord del agente igual al del supervisor
El récord que ve el agente se recalcula con las mismas reglas que la rejilla del supervisor y **se refresca solo cada 30 s** (y al volver a la pestaña). El checador solo abre el portal; la incidencia sale del récord del supervisor.
**Vacaciones:** autorizadas en **verde** (tanto en la semana del agente como en la rejilla del supervisor); solicitadas sin autorizar en **ámbar** («V · pend.»); rechazadas en **rojo** («No aut.»).

## 6 · Nombres sincronizados en Asistencia (caso Kenia / María Fernanda)
Al renombrar a alguien en Equipo, su fila de Asistencia se une a la nueva (días, notas y horas pasan al nombre nuevo; si hay choque, gana lo nuevo). En Conekta, además, la fila duplicada se repara sola al abrir Asistencia. Archivos: `store.fusionar_nombres`, `routers/asistencia.py`, `routers/campanas.py`.

## 7 · Equipo: «No cambiaste nada» ya dice el horario actual y la tabla no se queda vieja (caso Vero)
- El mensaje ahora dice, por ejemplo, «No cambiaste nada. El horario que tiene ahora es 09:00 a 18:00 …» y refresca la tabla al instante.
- La tabla de Equipo se actualiza sola cada 45 s, al volver a la pestaña y al enfocar la ventana (sin interrumpir si se está escribiendo en el buscador).

## Archivos
Nuevos: `app/asistencia/saldos.py`, `app/asistencia/saldos_semilla.json`, `app/asistencia/home.py`, `tests/test_parche_18_28.py`.
Modificados: `app/asistencia/{vacaciones,store}.py`, `app/routers/{vacaciones,asistencia,auxiliares,campanas}.py`, `app/campanas/conekta.py`, `app/frontend/{dashboard,auxiliares}.html`, `tests/conftest.py`.

## Cómo probar tras instalar
1. `pytest tests/test_parche_18_28.py` (28 pruebas). En mi copia completa fallan solo 6 de correo y 5 módulos no cargan por archivos que solo existen en el servidor (igual que en 18.27).
2. Un agente con saldo ve el chip en Mi asistencia; uno con 0 no puede solicitar. Un supervisor ve «Vac. N d» bajo cada nombre.
3. Un supervisor programa Home para mañana: ese agente, al iniciar, debe pedir foto y ubicación solo; otro sin programar solo ve Site.
4. Campanita: abrir el panel y comprobar que el número baja a 0.
5. Renombrar a alguien en Conekta: Asistencia no duplica fila.
6. Equipo: intentar guardar sin cambios muestra el horario actual.

## Marcha atrás
Reponer los archivos modificados del 18.27 y borrar los nuevos. Los JSON de saldos y Home pueden quedarse sin efecto.
## Pendiente
Comparar el archivo de vacaciones contra la plantilla real del dash (quién está en uno y no en el otro; hay un No. 90311 repetido) con datos de producción.
