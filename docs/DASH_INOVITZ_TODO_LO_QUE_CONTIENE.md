# Dashboard Inovitz: todo lo que contiene hoy

Documento de referencia del dash tal como queda con el parche 18.29 (corte: 26 de noviembre de 2026). Describe qué hay, quién lo ve, qué regla aplica y dónde vive cada dato. Está escrito para Dirección, Calidad y TI; si una regla cambia, este archivo se actualiza junto con el LEEME del parche.

Convención: «Dirección» son Ramsés Rangel, Jeremy, Luis Luna y Arturo Jiménez. «Supervisor» es todo el personal de liderazgo que no es Dirección. «Agente» es una cuenta local de operación. Donde diga «solo Jeremy» o «Ramsés y Jeremy» es porque el servidor lo exige, no solo la pantalla.

## Índice

1. Qué es y cómo está armado
2. Perfiles y accesos
3. Navegación y vistas por perfil
4. Vistas operativas: KPIs, Calidad, Producción, Pendientes
5. Asistencia: códigos, reglas, alertas y retros
6. Vacaciones y saldos
7. Home office programado
8. Auxiliares (checador del agente) y guardia de fin de semana
9. Equipo, Headcount, campañas y Liderazgo
10. Vistas de Dirección: En vivo, Historial de cargas, Licencias y Equipo, Finanzas, Rentabilidad y Contrato
11. Campanita (notificaciones) y correos automáticos
12. Flujo de datos y procesos programados
13. Seguridad y privacidad
14. Variables de configuración
15. Catálogo de rutas (API)
16. Dónde se guarda cada cosa
17. Límites conocidos y pendientes
18. Historia de parches 18.x

---

## 1. Qué es y cómo está armado

El dash centraliza los KPIs operativos y de Calidad de las campañas de Inovitz en un solo sitio de consulta, y además es la herramienta de asistencia, vacaciones, checador de agentes y captura administrativa.

**Piezas de la aplicación**

- Backend en FastAPI con SQLAlchemy, publicado en el servidor de Ángel (Debian, detrás de nginx). Todo lo que se calcula o se decide de permisos ocurre en el servidor.
- El dash es una sola página, `dashboard.html`. El servidor la entrega en la ruta `/` con los datos y la sesión ya inyectados (marcadores `window.__periodData`, `__currentSession`, `__bitacora`, `__campanas`), de modo que el navegador no pide los datos operativos por separado al abrir.
- Otras pantallas: `/auxiliares` (checador del agente), `/guardia` (guardia de fin de semana), la pantalla de acceso (`login.html`) y el service worker `/sw.js` para avisos push.
- Inicio de sesión de personal con Microsoft Entra ID (grupo de seguridad «Dashboard Inovitz - Acceso»; con «Asignación requerida» pendiente de confirmar con TI). Los agentes entran con cuenta local (No. de empleado y contraseña).
- Fuente de datos operativos: la bitácora de Excel en SharePoint (leída con Microsoft Graph, permiso Sites.Selected de solo lectura sobre el sitio OperacionesInovitz) más una capa de capturas hechas desde el propio dash en la base PostgreSQL `bitacora`. Asistencia, vacaciones, saldos, Home y checadas viven en archivos JSON en disco; Auxiliares y guardias, en la base de evidencia (SQLite o PostgreSQL).
- Regla de diseño constante: no hay tablas ni SQL nuevos para funciones nuevas; todo lo reciente se apoya en las tablas de lotes (`dash_lote`, `dash_fila`, `dash_config`, `dash_retro`) o en archivos JSON con candado y escritura atómica.

---

## 2. Perfiles y accesos

### 2.1 Los tres perfiles

| Perfil | Quién | Con qué entra | Qué puede ver |
|---|---|---|---|
| Dirección | Ramsés Rangel, Jeremy, Luis Luna, Arturo Jiménez | Microsoft (Entra ID) | Todo, incluido lo administrativo y de rentabilidad |
| Supervisor | Líderes y supervisores del directorio fijo, y cualquier persona de Equipo/Liderazgo con correo y sin baja (desde 18.13) | Microsoft (Entra ID) | Solo lo operativo |
| Agente | Personal de operación con cuenta local | No. de empleado y contraseña | Únicamente `/auxiliares` y `/guardia` |

**Directorio fijo sembrado (12 personas, 25-sep-2026)**

| Perfil | Personas |
|---|---|
| Dirección (4) | Ramsés Rangel, Jeremy Resendiz, Luis Luna (Buzzword), Mario Arturo Jiménez (Buzzword) |
| Supervisor (8) | Rodrigo Contreras, Daniel Rivera, Elizabeth Martínez, Kenia García, Mariana Ramírez, Janet Lara, David Germán, Luis Ubando |

El acceso de Jeremy está garantizado a nivel aplicación aunque faltara de la lista.

Cómo se decide el perfil:

- Hay un directorio fijo en `access/profiles.py` con 12 personas sembradas (4 Dirección, 8 Supervisor). Jeremy siempre es Dirección. Existe una salvaguarda para no quedarse sin ningún Dirección.
- Quien se captura en Equipo o Liderazgo con correo y sin baja entra como Supervisor sin que nadie edite el directorio (parche 18.13).
- El Agente no usa Microsoft: se registra con su No. de empleado, su nombre y una contraseña; el sistema valida contra la hoja Agentes de la bitácora (número existente, activo, nombre coincidente sin importar acentos ni orden, mínimo dos palabras). La cuenta queda «pendiente» hasta que Dirección la aprueba.
- Un Agente que intente cualquier ruta del dash distinta de Auxiliares o guardia recibe 403 del servidor.

### 2.2 Cuentas locales de agente

- Contraseña con hash scrypt y sal propia; mínimo 10 caracteres con mayúscula, minúscula y número.
- 5 intentos fallidos seguidos bloquean 15 minutos; 10 bloquean hasta que Dirección restablezca.
- Mensajes de error genéricos (no revelan si el número existe) y comparación en tiempo constante.
- Si el agente olvida su contraseña o se bloquea, solo Dirección la restablece: se genera una temporal que se muestra una sola vez y el agente la cambia al entrar (parche 18.8).
- Dirección administra todo desde el cuadro «Control de acceso de agentes» dentro del dash (acciones: aprobar, rechazar, restablecer, desbloquear, baja). El enlace viejo `/accesos-agentes` abre ese mismo cuadro.

### 2.3 Quién puede qué (resumen de permisos que exige el servidor)

| Acción | Quién |
|---|---|
| Ver KPIs, Calidad, Producción, Pendientes, Asistencia, Auxiliares | Supervisor de la campaña y Dirección |
| Ver Licencias y Equipo, Finanzas, Rentabilidad y Contrato | Solo Dirección |
| Capturar o corregir Facturación, Licencias y Equipo, Otros costos, Rentabilidad y Contrato | Solo Ramsés y Jeremy (`ADMIN_CAPTURA_QUIENES`); Luis y Arturo solo leen |
| Ver el Historial de cargas | Solo Jeremy |
| Deshacer una carga | Jeremy cualquiera; un Supervisor solo la suya |
| Cerrar o reabrir mes, plantilla contratada | Dirección |
| Crear campañas («Nueva campaña») | Jeremy y Ramsés (`CAMPANAS_ADMINS`) |
| Modificar la asistencia de una campaña | Supervisor de ESA campaña y Dirección |
| Dar y quitar retros de líder | Solo Ramsés y Jeremy (`RETROS_LIDER_QUIENES`) |
| Cargar saldos de vacaciones, actualizar datos ahora, revisar biométrico, reactivar personal | Dirección |
| Descargar los Excel de asistencia y pendientes | Supervisor de la campaña y Dirección |
| Quitar todos los datos de asistencia de una campaña | Solo Dirección |

---
## 3. Navegación y vistas por perfil

### 3.1 Selector de alcance (scope)

Arriba del dash se elige qué se está mirando:

- **General Inovitz**: vista consolidada.
- **Una campaña**: Conekta (la de siempre, con datos de la bitácora de Excel) y las campañas creadas desde el dash (hoy, por ejemplo, Getnet Onboarding, Contra Cargos, IR Leads y Líneas Aéreas; la lista crece cuando Jeremy o Ramsés dan de alta otra).
- **Liderazgo y administración**: solo Dirección. Muestra KPIs, Asistencia y Equipo de los Team Leaders y supervisores.
- **Nueva campaña**: solo Jeremy y Ramsés. Asistente con plantilla Excel del layout de personal.

### 3.2 Pestañas y quién las ve

| Pestaña | Supervisor | Dirección | Notas |
|---|---|---|---|
| KPIs | Sí | Sí | Operativo |
| Calidad | Sí | Sí | Operativo |
| Producción | Sí | Sí | Operativo |
| Pendientes | Sí | Sí | Con descarga a Excel |
| Asistencia | Sí (su campaña) | Sí | Ver sección 5 |
| Auxiliares | Sí | Sí | Estado en vivo de los agentes |
| Equipo | Sí | Sí | Alta, baja, edición de personal |
| Headcount | No | Sí | Todo el personal de todas las campañas, CSV |
| En vivo | No | Sí | Tablero de Auxiliares de todas las campañas |
| Historial de cargas | No | Solo Jeremy | Auditoría y deshacer |
| Licencias y Equipo | No | Sí | Tarjetas de licencias y equipo |
| Finanzas | No | Sí | Facturación y costos |
| Rentabilidad y Contrato | No | Sí | Utilidad contra meta |

El servidor es quien quita las llaves de datos; no es solo ocultar con CSS. Para el Supervisor se eliminan del payload `rentabilidad`, `licencias`, `facturacion` y `otros_costos` (`SUPERVISOR_HIDDEN_KEYS`).

### 3.3 Modo Ticket / Portafolio (solo Dirección)

Dirección alterna entre dos modos:

- **Ticket**: KPIs, Calidad, Producción, Pendientes y Asistencia.
- **Portafolio**: KPIs, Calidad, Licencias y Equipo, Finanzas y Rentabilidad y Contrato. Los paneles de tendencia aparecen únicamente aquí.

### 3.4 Campañas nuevas

Una campaña creada desde el dash trae las pestañas Equipo, Asistencia, Auxiliares e Historial. Los KPIs, Calidad y Producción por campaña son parte de la visión «rompecabezas» que sigue pendiente (ver sección 17).

---

## 4. Vistas operativas

### 4.1 KPIs

Resumen de la operación del periodo elegido (mes o día), con comparativo contra meses anteriores. Los datos vienen de las hojas KPIs Diarios y Tickets Diarios de la bitácora (o de la capa de cargas del dash). La **Respuesta Final** se muestra en horas desde 18.26.

### 4.2 Calidad

- Puntaje ponderado por ticket: 100 menos la suma del peso de cada criterio marcado «No». Fórmula validada contra el Excel original (0 discrepancias en 2,996 evaluaciones).
- Dos esquemas de criterios: Experts y SMB con 10 criterios; Tech Champs con 6.
- Desde 18.20 las retros de calidad cuentan dentro del porcentaje.
- Carga por plantilla «Calidad Interna»; llave de la fila: parte, fecha, No. de empleado y ticket.

### 4.3 Producción

Compara lo trabajado contra la capacidad: **4 tickets por hora × 8 horas por jornada**. Se cruza por nombre y por No. de empleado con la hoja Agentes, por lo que editar nombre o número desde Equipo mantiene un alias para no romper el cruce.

### 4.4 Pendientes

- Pendiente = ticket en «En espera» o «Escalado» (o sin estatus y sin cierre) al corte que se está viendo.
- Antigüedad en días hábiles.
- **Fuera de SLA** = en gestión del equipo (sin escalar) y con más de 72 horas hábiles.
- Descarga a Excel (Supervisor y Dirección): se arma en el servidor con la copia más reciente de la bitácora; el navegador nunca recibe la lista de folios hasta que se pide el archivo.

### 4.5 Cargas por plantilla

Desde el dash se pueden cargar cuatro plantillas: **KPIs Diarios, Tickets Diarios, Calidad Interna y Altas** de personal. Flujo: leer el Excel, revisar (vista previa con la validación del navegador), confirmar (el servidor vuelve a validar todo). Lo cargado vive como capa encima del Excel y **gana la última carga de cada llave**:

| Plantilla | Llave natural |
|---|---|
| KPIs | fecha y No. de empleado |
| Tickets | folio (reemplaza todos los renglones de ese folio) |
| Calidad | parte, fecha, No. de empleado y ticket |
| Altas | No. de empleado |

Mes cerrado: se bloquea la carga hasta el cierre configurado (`BITACORA_CERRADO_HASTA_MES`, línea base configurada hasta septiembre; los cierres hechos desde el dash se suman a esa línea). Dirección cierra y reabre meses. Cada carga queda en el Historial y se puede deshacer (el lote pasa a «revertido», no se borra nada).

### 4.6 Fuente de datos: Excel o base

Dirección (desde el Historial de cargas) elige la fuente de las cinco hojas de operación (Agentes, Tipificaciones, KPIs Diarios, Tickets Diarios, Calidad Interna): **excel** (el Excel manda y lo cargado se mezcla encima) o **base** (todo sale de lo guardado; el Excel se ignora en esas hojas). Hay una tarjeta de migración que copia lo del Excel a la base sin pisar lo ya cargado desde el dash, se puede repetir y se puede regresar de fuente en cualquier momento. Las hojas administrativas (rentabilidad, licencias, inventario, otros costos, facturación) se siguen leyendo del Excel y se les mezcla encima la captura administrativa (sección 10).

---

## 5. Asistencia

### 5.1 Qué es la pantalla

Cuadrícula por campaña: una fila por agente, una columna por día, con la letra del código del día. Se alimenta de tres cosas, y el orden de prioridad importa: **1) lo que el supervisor captura a mano (incidencias), 2) las checadas del biométrico contra el horario, 3) las guardias de fin de semana.** Lo manual siempre gana sobre lo calculado.

La ficha del día muestra el nombre del código; en Checadas, al tocar una celda salen entrada y salida (para hoy, «en turno»; para días pasados sin salida, «sin salida»). El Excel del histórico baja con hojas Resumen (por agente: A, R, F, FJ, FI, D, V, INCG, G, GP, horas en sitio y extra) y Detalle.

### 5.2 Códigos

| Código | Significado | Origen | Color |
|---|---|---|---|
| A | Asistencia: entrada hasta el minuto 11 | Calculado | Verde |
| R | Retardo: entrada después del minuto 11 | Calculado | Naranja |
| D | Descanso | Supervisor | Azul |
| V | Vacaciones (14 días naturales de anticipación) | Supervisor o solicitud del agente | Azul; verde teal cuando está autorizada en la vista del agente |
| VU | Vacación urgente: permiso especial, requiere motivo, individual, siempre permitida | Supervisor | Azul |
| AM | Asistencia puesta a mano (gana sobre las checadas) | Supervisor | Se ve como A |
| RM | Retardo puesto a mano (gana sobre las checadas) | Supervisor | Se ve como R |
| INCG | Incapacidad | Supervisor | Naranja |
| FJ | Falta justificada (motivo obligatorio) | Supervisor | Naranja |
| FI | Falta injustificada | Calculada o supervisor | Rojo |
| G | Guardia en casa (sábado o domingo, con evidencia de entrada en la pantalla de guardia) | Supervisor + agente | — |
| GP | Guardia presencial (sale del biométrico) | Supervisor + checador | — |

Notas importantes:

- **F ya no existe como código propio.** Una falta calculada es FI «por revisar»; el supervisor la puede convertir en FJ con motivo. Si el archivo trae F, se lee como FI.
- **Falta calculada:** día entre semana sin checada y sin nada capturado = FI cuando ya pasó el día, o cuando hoy van más de 60 minutos desde la hora de entrada. También cuenta una falta oficial de RH en el biométrico.
- Si una persona no tiene ninguna checada no se adivina nada: solo salen las incidencias que capturó el supervisor.
- Cualquier otro texto en un archivo cargado se guarda como «?» y se reporta como aviso. Las filas con «(borrar)» o «(ejemplo)» se ignoran.
- Colores (decisión del 26-oct): un verde, un rojo, un naranja de atención y un azul compartidos en todo el dash; el naranja de marca (#f45b2e) no se usa como estatus.

### 5.2 bis Fuente de cada día (checador o plataforma)

Entre semana o en fin de semana, un día puede venir del checador (biométrico) o de la plataforma (Auxiliares y guardia). Si hay ambas fuentes el mismo día, la prioridad es: **GP marcada por el supervisor > registro de la plataforma > checador**. La ficha del día indica «Registrada por» checador o plataforma.

### 5.3 Horarios y horas

- Horario con historia (`hh`): cada cambio rige «a partir de» una fecha y los días anteriores conservan su horario, para que un cambio de 10 a 7 no vuelva retardos o faltas los días de antes.
- Jornada en sitio: 9 horas = 8 laborables + 1 de comida fija (la comida se descuenta como 1 hora fija aunque la real sea distinta).
- Horas extra: las autoriza el supervisor desde Checadas (autorizar, rechazar, revertir). RH tiene apagadas las extras desde el 1-oct-2026, así que el dash las calcula con las checadas y solo cuenta como extra lo que pasa de 15 minutos (`ASISTENCIA_EXTRA_TOL_MIN`).
- Guardias de fin de semana: entró = A o R contra la hora de la guardia; no entró = falta ya pasado el día. El supervisor marca G (casa) o GP (presencial) y, si quiere, el horario de esa guardia.

### 5.4 Alertas de la cuadrícula

| Alerta | Regla |
|---|---|
| Retardos | «2 retardos en la semana» o «3 en el mes» |
| Faltas | «3 faltas en 30 días» |
| Baja procedente | La 4.ª falta cuando la primera de la ventana tiene 29 días o menos (LFT art. 47 fracc. X, más de 3 faltas en 30 días) |
| Racha sin descanso | Crítica al 7.º día seguido; ámbar cuando hoy es el día 6 |

### 5.4 bis Quién sale en la cuadrícula

Quien salió de la plantilla (se quitó de la hoja Agentes o se dio de baja en Equipo) aparece solo en las semanas donde todavía tiene algo registrado (checadas o incidencias); en las demás ya no sale, no cuenta en «N agentes» ni genera retros nuevas (18.26). Un nombre guardado que no coincide exacto se junta con la persona si tiene el mismo No. de empleado o si las palabras de un nombre están en el otro (mínimo dos) y solo hay una persona así.

### 5.5 Quién puede modificar

Solo quien aparece como líder o supervisor de ESA campaña, o Dirección (`asistencia/permisos.py`). La lista se arma sumando tres fuentes: la columna de puesto de la hoja Agentes (líder o supervisor), la variable `ASISTENCIA_SUPERVISORES_<CAMPAÑA>` y, solo si las dos anteriores no dieron a nadie, una lista base fija. Se reconoce a la persona por correo o por nombre (sin acentos y sin importar el orden). Aplica a incidencias, asistencia a mano, guardias, horas extra, cargar archivos y descargar el histórico. `ASISTENCIA_RESTRINGIR_SUPERVISOR=off` apaga la restricción.

### 5.6 Salida anticipada

Se registra con una nota y genera un correo a Ramsés y Jeremy.

### 5.7 Retros de asistencia

Las retroalimentaciones de asistencia se generan desde `RETRO_DESDE` (2 de noviembre de 2026):

- **Una por cada FI**, a partir del día siguiente a la falta (el día de hoy todavía se puede corregir).
- **Retardos:** una por el 2.º y otra por el 3.er retardo del mes calendario.
- «Sin checar» cuenta como falta hasta que se corrija.
- Se documentan con la minuta **RDN-FO-04 v06** y la Solicitud de Ausencia en PDF.
- Una retro pendiente sale de la lista cuando se guarda la minuta, se quita con la «x» (el Supervisor que la quita genera un correo) o se corrige la incidencia.
- **Aviso de 48 horas:** si una retro lleva 48 horas sin minuta ni quitarse, entra en **un solo correo-resumen al día** a Ramsés y Jeremy (no uno por retro). Variables: `RETRO_AVISO_HORAS`, `RETRO_AVISO=off`. Se revisa tras cada reporte del navegador y cada hora de lunes a viernes.
- **Retros de líder** solo las dan Ramsés y Jeremy. Existe el interruptor «Puede brindar retros» por persona.
- Las retros de Calidad (ticket) viven aparte y cuentan en el porcentaje de Calidad (sección 4.2).

### 5.8 Sincronización con el biométrico (checadas)

- La API de asistencia de TI es de solo lectura y el token nunca sale del servidor; el navegador solo habla con las rutas del dash.
- Sincroniza de lunes a viernes de 08:00 a 22:00 (CDMX). Fin de semana solo si hay GP marcada (por defecto de 07:00 a 23:00).
- Cada ciclo trae los últimos 14 días (60 la primera vez) del cálculo oficial de RH y las checadas de hoy de forma incremental.
- Solo se guardan personas cuyo No. de empleado está en la hoja Agentes (y la campaña lo tenga sincronizado); el token ve toda la empresa INOVITZ y no se puede limitar, así que el resto se descarta. No se guardan personas de otras áreas.
- Si la API responde 401 o 403 se detiene todo y espera con tiempos crecientes (1 h, 2 h, 4 h, tope 12 h) para no provocar bloqueo de IP; el mensaje al usuario nunca incluye el token.
- Excluidos de la plantilla operativa por no ser operativos (lista `NO_OPERATIVOS` en la pantalla de Asistencia): Ramsés Rangel, Rodrigo Contreras y Jorge Armando García (apoyo ocasional de Buzzword). Para sacar a alguien más se agrega a esa lista.
- **Revisar biométrico** (solo Dirección): para cada persona sin asistencia, pregunta a la API (solo lectura) y clasifica: conectada, sin registros, otro número (sugiere candidatos) o desconocida. La causa más común es un No. de empleado distinto entre Equipo y el biométrico.

### 5.9 Tiempo real

El stream (Server-Sent Events) solo avisa «hay versión N»; el navegador vuelve a pedir los datos con sus permisos de siempre. Hay respaldo por sondeo. Los datos de Equipo se refrescan solos cada 45 segundos y al volver a la pestaña.

---
## 6. Vacaciones y saldos

### 6.1 Flujo del agente

1. El agente solicita desde su pantalla un rango de fechas. Se le indica cuál es la primera fecha que puede elegir (14 días naturales de anticipación, `ASISTENCIA_VAC_DIAS`). La vacación urgente no se le menciona: la registra el supervisor.
2. La solicitud queda **pendiente**. Límites: máximo 30 días por solicitud, máximo 3 pendientes a la vez y dentro del año siguiente. El agente puede retirar una pendiente.
3. El supervisor de la campaña (o Dirección) revisa una vista previa (récord del agente, días pedidos, quién más pide o ya tiene vacaciones esas fechas) y **autoriza o rechaza** (el rechazo lleva motivo).
4. Al autorizar, cada día del rango queda como V en Asistencia, igual que si el supervisor lo hubiera capturado. La regla de anticipación se evalúa con la fecha en que se solicitó, no con la de hoy, para que una solicitud válida no se caiga por tardanza del supervisor.
5. Correo a Ramsés y Jeremy en los tres momentos (solicita, autoriza, rechaza) y aviso dentro del dash (campanita) al supervisor y a Dirección.

### 6.2 Saldos (parche 18.28)

- Semilla: `VACACIONES_INO.xlsx` de Recursos Humanos (hoja INOVITZ), 42 empleados, con corte al **24 de noviembre de 2026**. Viaja con el parche (`saldos_semilla.json`).
- Fórmula: **disponibles = total del archivo − días V o VU con fecha posterior al corte.**
- Solo cuentan días hábiles de lunes a viernes (`VACACIONES_DIAS_CUENTAN="0,1,2,3,4"`); sábados y domingos dentro de un rango no descuentan.
- El agente no puede solicitar más días de los que le quedan libres (disponibles menos lo que ya tiene en pendientes). Al autorizar se revisa otra vez.
- Quien no aparece en el archivo no se bloquea (no hay con qué compararlo) y se avisa a Dirección al cargar.
- Las vacaciones que el supervisor captura directo en Asistencia también descuentan, pero esas no se bloquean por saldo; solo se bloquean la solicitud del agente y su autorización.
- El saldo **no crece solo** con los aniversarios: cuando RH manda el archivo actualizado, Dirección lo carga en Headcount → «Saldos de vacaciones».

### 6.3 Dónde se ve el saldo

- **Agente:** chip «Vacaciones disponibles: N días» en Mi asistencia y aviso en la solicitud. Si ya no tiene, no aparece el botón de solicitar y el servidor rechaza.
- **Supervisor:** bajo el nombre en la rejilla de Asistencia («Vac. N d»), y en la bandeja y vista previa el saldo del agente contra los días que pide. No puede autorizar si no alcanza.
- **Dirección:** columna «Vacaciones» y tarjeta «Saldos de vacaciones» en Headcount, con botón para cargar un Excel nuevo (mismo formato). La fecha de corte pasa a ser la de la carga.

### 6.4 Cómo se ve

Autorizada: verde (teal en la vista del agente, clase `.att-V`). Pendiente: ámbar con «V · pend.». Rechazada: rojo con «No aut.».

---

## 7. Home office programado (parche 18.28)

- El supervisor (o Dirección) programa por campaña qué agentes trabajan en Home office y qué días, de preferencia con un día de anticipación. Se guarda en `data/asistencia/<campaña>.home.json`; solo se conservan hoy y días futuros.
- **Hoy programado:** el agente entra directo a Home. El autenticador le pide su foto y su ubicación y continúa; ya no elige.
- **Hoy no programado:** el agente no puede entrar como Home. Debe checar en el biométrico físico de la oficina y entrar como Site.
- `AUXILIARES_HOME_PROGRAMADO=0` apaga la regla y Home vuelve a ser libre (como hasta el 18.27).
- Antes de instalar el 18.28 los supervisores deben programar el Home de quienes lo usan; de lo contrario esos agentes tendrán que checar en oficina.

---

## 8. Auxiliares y guardia de fin de semana

### 8.1 Qué es

Auxiliares es el checador del agente (`/auxiliares`) y a la vez el tablero en vivo del supervisor. El agente marca en qué está durante su jornada; el supervisor ve quién está en línea, en comida, etc., y cuánto lleva.

### 8.2 Estados

En línea, Comida, Personal, Retro supervisor, Capacitación, Reunión, RH y Problemas técnicos. «Sin conexión» no se guarda como estado: es el hueco entre tramos dentro del horario.

Cada tramo se guarda en una sola tabla (`aux_evento`: una fila por tramo, con inicio y fin en UTC, fecha por día local CDMX). Solo hay un tramo abierto por persona; cambiar de estado cierra el anterior y abre el nuevo.

### 8.3 Latido y desconexión

- La pantalla manda un latido cada minuto.
- Si pasan más de **180 s** sin latido estando «En línea», el tramo se corta en el último latido y queda sin conexión.
- En Comida, Personal y demás estados declarados el agente puede bloquear o suspender su equipo, así que el hueco tolerado es de **7,200 s** (`AUXILIARES_GAP_AUSENTE_SEG`).
- Un tramo abierto de un día anterior se cierra solo en su último latido.

### 8.4 Límites de tiempo

| Estado | Límite | Aviso al agente |
|---|---|---|
| Comida | 60 min, una vez al día (suma todo el día) | A 10 minutos de terminar, y otro al pasarse |
| Personal / baño | 15 min cada vez | A 3 minutos de terminar, y otro al pasarse |

- Los tramos seguidos del mismo estado se juntan: un corte de conexión a media comida no reinicia el reloj.
- Con los avisos del dispositivo activos, el agente recibe una notificación por tramo cuando está por terminar su tiempo.
- El supervisor de la campaña (y Dirección) ve en la campanita a quién ya se pasó, mientras siga pasado y hasta una hora después de que regresó, además de los excesos de «ayer».
- Los límites son de consulta: no bloquean ni sancionan.
- Variables: `AUXILIARES_LIM_COMIDA`, `AUXILIARES_LIM_PERSONAL`, `AUXILIARES_AVISO_COMIDA`, `AUXILIARES_AVISO_PERSONAL`.

### 8.5 Site y Home

- **Site (oficina):** exige la checada del biométrico de hoy. La salida es la checada; no hay botón de salida. Desde 18.27 aplica a todas las campañas con biométrico sincronizado (`AUXILIARES_SITE_EXIGE_CHECADA`, 0 lo apaga).
- **Home:** exige foto y ubicación al iniciar y al terminar la jornada, y **dos verificaciones aleatorias de presencia** por jornada: el agente tiene 15 minutos para responder y su ubicación debe estar a menos de 500 m de la de su entrada. Si no cumple o no responde se avisa por correo a Ramsés y Jeremy; el correo lleva persona, hora y distancia aproximada, nunca foto ni coordenadas. Los momentos de los retos se calculan con una función pseudoaleatoria (HMAC con `SESSION_SECRET`): el agente no los puede adivinar y no se guardan. Reto 1 cae entre 60 y 240 minutos después de la entrada; reto 2, entre 270 y 450. Un reto que cae durante una pausa se pospone 10 minutos tras el regreso.
- Desde 18.28 Home solo se puede usar si el supervisor lo programó para ese día (sección 7).

### 8.6 «Mi asistencia» (pantalla del agente)

Récord del agente del mes (asistencias, retardos, faltas, vacaciones, descansos), con la misma regla que ven los supervisores (calculada en el servidor con `asistencia/registro.py`). Se actualiza sola cada 30 segundos. Desde ahí el agente también solicita vacaciones y ve sus saldos.

### 8.7 Guardia de fin de semana (`/guardia`)

- Cuentas locales (sección 2.2). El agente registra su entrada y su salida con foto y ubicación; la pantalla manda latidos y el sistema calcula si entró a tiempo (A), tarde (R) o no entró (falta).
- Modalidad: casa u oficina. En casa se pide foto, ubicación y verificaciones; en oficina la asistencia sale del checador y para elegirla el sistema debe ver primero la checada de hoy (si no está, la elección queda pendiente).
- Pausas durante la guardia: comida (una vez, 60 min) y personal (15 min seguidos; 45 en el día). Solo se guarda hora de inicio y fin; los excesos se ven, no se bloquean; la comida sigue descontándose como 1 hora fija. Con una pausa en curso no se pide la verificación.
- Vigilancia por correo a Ramsés y Jeremy: «se conectó tarde» (más de 11 min tras la hora) y «no se ha conectado» (60 min sin entrada). GP usa «no ha checado» y solo avisa si la última sincronización con el checador fue buena (menos de 15 minutos). Un aviso por persona, día y tipo.
- Avisos push (Web Push con VAPID) para iPhone, Android y PC: verificación de presencia (a la hora y un recordatorio), registrar entrada y terminar jornada. El aviso es genérico y al tocarlo abre `/guardia`.

### 8.8 Tablero En vivo

Solo Dirección. Reúne el estado de Auxiliares de todas las campañas al momento.

---
## 9. Equipo, Headcount, campañas y Liderazgo

### 9.1 Equipo (por campaña)

Panel de personal de la campaña con alta, baja, lápiz de edición y descarga de plantilla Excel.

- **Alta:** por layout de personal (plantilla Excel con columnas: No. de empleado, apellido paterno, apellido materno, nombre, ingreso, rol, posición, correo, hora de entrada y salida, inicio y fin de comida). Se lee, se revisa con vista previa y se confirma; el servidor revalida.
- **Rol y posición son cosas distintas.** Rol (Agente, Team Leader, Supervisor) define permisos: quién marca en Auxiliares y quién ve y modifica la campaña. Posición (solo agentes, propia de cada campaña, por ejemplo «Cobranza» o «Atención») solo se pide si la campaña la define. «Administrativo» no se da de alta aquí: es del grupo Liderazgo y administración.
- **Edición (lápiz):** nombre, No. de empleado, correo, ingreso, posición y horario. Cada edición es un lote nuevo con la misma clave (gana el más reciente), así que queda en el Historial y se puede deshacer. Si cambia el número, la fila anterior queda marcada como movida. Si no se cambió nada, el dash lo dice («No cambiaste nada») e incluye el horario actual de la persona y refresca la tabla.
- **Quien viene de la hoja Agentes** (origen «hoja», caso de Conekta): se edita horario, nombre y número; la posición y el ingreso se cambian en la hoja. La capa se aplica al leer: el proceso que lee el Excel sigue viendo el nombre y el número de la hoja, así KPIs, tickets y calidad cruzan, y el dash muestra el nombre nuevo (alias de empate).
- **Quien se dio de alta desde el dash** (origen «dash»): se edita todo.
- **Sincronización de nombres (18.28):** un cambio de nombre o número se propaga a asistencia, checadas y registros ya guardados (`fusionar_nombres`, `_sana_nombres`, `_renombra_asistencia`), para que el agente y el supervisor vean el mismo récord.
- **Baja:** con fecha, motivo y alcance; se deshace desde el Historial. La persona deja de salir en Equipo, Asistencia y Auxiliares y pasa al filtro «Bajas». Regla de siempre: una campaña no se queda sin Agentes ni sin Supervisor (el aviso pide asignar primero a otra persona).
- **Reingreso (18.15):** quien está de baja se puede volver a dar de alta con el mismo No. de empleado; lo que se captura ahora sustituye lo anterior y la persona vuelve a Asistencia, Auxiliares y checador.
- **Reactivar (18.27):** botón en el filtro Bajas que regresa a una persona con su información previa.
- **Eliminar campaña (18.15):** cada campaña creada desde el dash (no la base Conekta) tiene el botón «Eliminar campaña» y se puede volver a crear.
- Los formatos y descargas llevan el nombre de la campaña (18.15).
- **Cambio de campaña** de una persona (18.12).
- El interruptor «Puede brindar retros» marca quién puede dar retroalimentación.
- La tabla se refresca sola cada 45 segundos.

### 9.2 Headcount (Dirección)

Una sola lista con todo el personal de todas las campañas: nombre, No. de empleado, rol (Agente, Team Leader, Supervisor o Administrativo), horario de entrada y salida y comida. Incluye campañas creadas desde el dash, Conekta (hoja Agentes) y el personal de Liderazgo y administración, sin bajas; quien cubre dos campañas sale en cada una. Se descarga en CSV. Aquí también se cargan los saldos de vacaciones (sección 6.2).

### 9.3 Crear una campaña (Jeremy y Ramsés)

Asistente de «Nueva campaña»: definición (nombre, tipo, contrato, posiciones, plantilla contratada, inicio de operación) más layout de personal. Se puede cambiar la configuración después y se puede deshacer la campaña completa mientras no tenga movimientos. Cada campaña se guarda como lotes en la base `bitacora` (módulos `campana`, `personal`, `baja`) y por eso aparece en el Historial.

Cada agente marca en SU campaña. Auxiliares tiene plantilla para la campaña definida en `GUARDIA_CAMPANA` (por omisión Conekta) y para las creadas desde el dash.

### 9.4 Liderazgo y administración (solo Dirección)

Alcance especial con KPIs, Asistencia, Equipo, y desde 18.27 las pestañas Headcount y En vivo, de los Team Leaders y supervisores. Reúne a los líderes de Conekta y las altas manuales sin campaña fija (administrativos o líderes que cubren varias). Se da de alta, baja, edita (lápiz), reactiva y se le asigna o quita campaña solo desde Dirección (18.16). Baja para todos: sin elegir alcance la persona sale de la empresa; si cubre varias campañas se puede dar de baja «solo de <campaña>». En Asistencia de este alcance hay retros de asistencia para Team Leaders y Supervisores (18.17), que solo dan Ramsés y Jeremy. Una persona con correo y sin baja aquí entra al dash como Supervisor.

---

## 10. Vistas de Dirección

### 10.1 Historial de cargas (solo Jeremy)

Lista de lotes (quién, cuándo, qué módulo, cuántas filas), con deshacer. Aquí también se ve la tarjeta de migración y el interruptor de fuente de datos (excel o base). Deshacer marca el lote como revertido; nada se borra.

### 10.2 Licencias y Equipo

Tarjetas por licencia o equipo con contratado, costo unitario y asignaciones, más el **costo de excedente**, que alimenta el Costo de Operación. El porcentaje de renta es informativo. Se captura desde el dash (sección 10.5).

### 10.3 Finanzas

Facturación por mes (llave «AAAA-MM»): por perfil, horas y tarifas, prefactura, factura al cliente y pago. Hay lector de prefactura Excel (estructura «Pre-Factura <Mes> <Año>»: ID de prefactura 00-00-00, tabla por Concepto, perfiles BILINGÜE, ESPAÑOL, TECH CHAMPS y CRÉDITO reconocidos por la descripción, hoja opcional «Detalle hrs Customer»). El lector solo propone; quien captura revisa y confirma. Solo Excel (no PDF ni imágenes). **Pago del cliente** propuesto = subtotal sin IVA, o el monto pagado capturado. Otros costos: un gasto por renglón; uno que viene del Excel se corrige o se quita con la misma llave.

### 10.4 Rentabilidad y Contrato

- Datos del contrato con la fecha desde la que rigen.
- **Utilidad meta: 30 %.** Verde con 30 % o más, ámbar de 25 a 30 %, rojo por debajo de 25 %. Se fuerza rojo con pérdida neta o contrato sin firmar.
- Motor de diagnóstico por reglas (no usa IA).
- El aro compara la utilidad contra la meta de 30 %.

### 10.5 Captura administrativa (18.21)

Cinco módulos de lote: `adm_fact` (facturación), `adm_otros` (otros costos), `adm_asig` (asignaciones de licencia o equipo), `adm_lic` (contratado y costo unitario de un renglón) y `adm_ctr` (contrato). Cada guardado es una carga con llave natural (la última gana), queda en el Historial, se puede deshacer y recalcula los números al momento. Lo guardado se mezcla encima del Excel de la bitácora. **No se bloquea por mes cerrado** (la facturación se captura cuando el mes ya cerró). Solo Ramsés y Jeremy capturan; Luis y Arturo ven; el Supervisor nunca recibe estas fichas ni puede llamar estas rutas.

---

## 11. Campanita y correos automáticos

### 11.1 Campanita

Panel de avisos del dash. Qué muestra, según el perfil:

- Vacaciones pendientes por autorizar (y, para Dirección, las resueltas hace poco).
- Retros pendientes de asistencia.
- Excesos de Comida y Personal (hoy, quien sigue pasado, quien regresó hace menos de una hora y los de ayer).
- Para Dirección, además, los avisos administrativos (rentabilidad, facturas, licencias, plantilla). El Supervisor recibe en la campanita únicamente lo operativo (KPIs, Calidad, Producción, Pendientes, Asistencia, Auxiliares e Historial); desde 18.26 tampoco ve nada administrativo en los avisos junto al selector de campaña ni en la frase bajo el saludo.
- «Pendiente de retroalimentación por N faltas» y «por retardos (N agentes)».

Comportamiento desde 18.28: el estado de leído se guarda en el navegador (`localStorage`, clave `nc_read`); abrir el panel marca como leído; lo que ya se resolvió sale de la lista; se limpia lo de más de 14 días.

### 11.2 Correos (siempre a `ASISTENCIA_NOTIFY_TO`, por omisión Ramsés y Jeremy)

| Evento | Correo |
|---|---|
| Registro, cambio o baja de una incidencia de asistencia | Aviso a gerencia |
| Salida anticipada | Aviso |
| Solicitud, autorización o rechazo de vacaciones | Aviso en cada paso |
| Retros de asistencia con más de 48 h | Un resumen al día |
| Retro quitada por un Supervisor | Aviso |
| Guardia: se conectó tarde, no se ha conectado, no ha checado | Una vez por persona, día y tipo |
| Verificación de presencia fallida o sin respuesta | Aviso con persona, hora y distancia aproximada |

Ningún correo lleva foto ni coordenadas.

---

## 12. Flujo de datos y procesos programados

| Proceso | Cuándo | Qué hace |
|---|---|---|
| Actualización por hora (`app.cron.daily_refresh`, timer de systemd) | Lunes a viernes, cada hora, hora CDMX | Baja la bitácora de SharePoint vía Graph y regenera `period_data.json`. Candado de archivo: no se encima. Si falla, conserva el archivo anterior; el reemplazo es atómico |
| Vigía de la bitácora (`app.cron.watcher`) | Cada 300 s, de 6 a 22 h (CDMX) | Revisa la fecha de modificación del Excel en SharePoint; si cambió lanza la misma actualización y los dashes abiertos avisan «Hay datos nuevos» |
| Botón «Actualizar datos ahora» (Dirección) | A demanda | Lanza la misma actualización. Un uso a la vez; espera de 120 s entre usos (`ACTUALIZAR_AHORA_SEG`) |
| Sincronización de checadas | Cada 120 s en horario de servicio (L-V 08:00-22:00) | Ver sección 5.8 |
| Vigilancia de guardias | Cada minuto | Correos de guardia (sección 8.7) |
| Revisión de retros | Tras cada reporte del navegador y cada hora L-V | Resumen diario de 48 h |
| Depuración de evidencia | Todos los días después de las 03:00 CDMX | Borra foto y ubicación vencidas (90 días); conserva horas y marcas de verificación |

Pipeline de cálculo (`app/data/pipeline.py`): lee la bitácora, aplica la capa de cargas del dash y entrega KPIs, Calidad, Producción, Pendientes, rentabilidad y licencias por periodo (mes y día). El servidor filtra por perfil antes de entregar. Los dashes abiertos se enteran de datos nuevos por versión (`/api/period-data/version`) y asistencia por stream.

---
## 13. Seguridad y privacidad

- **Todo se decide en el servidor.** La pantalla oculta cosas por comodidad; el servidor responde 401 (sin sesión), 403 (perfil o campaña no permitidos) y recorta los datos antes de entregarlos. Para el Supervisor las llaves administrativas ni viajan.
- **Fotos y ubicaciones** de guardias y Home se guardan en la base de evidencia (acceso restringido a TI) y **ninguna ruta del dash las devuelve**: el dash solo recibe «foto ✓ / ubicación ✓». Retención: 90 días (`EVIDENCIA_RETENCION_DIAS`); después se borran foto y ubicación y se conservan horas y marcas de verificación. La depuración corre sola cada día después de las 03:00 CDMX y también se puede correr a mano (`python -m app.guardias.depurar`).
- **Correos:** nunca llevan foto ni coordenadas.
- **Contraseñas de agentes:** hash scrypt con sal propia, política de 10 caracteres, bloqueos escalonados, restablecimiento solo por Dirección, mensajes genéricos.
- **Token de la API de asistencia:** vive solo en el servidor y no aparece en mensajes de error; el navegador nunca habla con la API del checador. El token ve toda la empresa INOVITZ y no se puede limitar, por lo que el servidor descarta a quien no sea de las campañas del dash.
- **Excel descargables** (asistencia, pendientes, Auxiliares): solo Supervisor de la campaña y Dirección; pasan por `xlsx_seguro.py`, que deja como texto plano cualquier celda que empiece con `=`, `+`, `-`, `@`, tabulador o retorno para evitar inyección de fórmulas.
- **Inyección en la página:** los datos inyectados escapan `</script>`.
- **Evidencia de verificación:** los momentos de los retos son pseudoaleatorios (HMAC con `SESSION_SECRET`) y no se guardan.
- **Sin secretos en el código:** Client Secret de Entra ID, token de asistencia, claves VAPID y de sesión se leen de variables de entorno.
- **Datos de personal en disco:** las carpetas de `data/asistencia` y `data/asistencia/checadas` deben tener permisos solo para el usuario del servicio.
- **Pendiente con TI:** «Asignación requerida» en la aplicación empresarial de Entra ID. Mientras esté en Sí, solo entra el grupo «Dashboard Inovitz - Acceso». Para que entre el personal capturado en Equipo/Liderazgo hay que ponerla en No **después** de comprobar con una cuenta de GrupoCSI no capturada que el dash no le abre nada (ver LEEME 18.13 y 18.14).

---

## 14. Variables de configuración

Todas son opcionales salvo las de conexión. Valor por omisión entre paréntesis cuando lo hay.

**Sesión y acceso**

| Variable | Para qué |
|---|---|
| `SESSION_SECRET` | Firma de sesiones y de los momentos de los retos |
| `ENTRA_CLIENT_SECRET` | Secreto de la aplicación en Entra ID |
| `DASHBOARD_URL` | Dirección pública del dash (enlaces en correos) |
| `CAMPANAS_ADMINS` | Quién crea campañas (por omisión Jeremy y Ramsés) |
| `ADMIN_CAPTURA_QUIENES` | Quién captura Facturación, Licencias, Otros costos y Contrato (por omisión Jeremy y Ramsés) |
| `RETROS_LIDER_QUIENES` | Quién da retros de líder (por omisión Ramsés y Jeremy) |

**Datos y bitácora**

| Variable | Para qué |
|---|---|
| `PERIOD_DATA_PATH` | Ruta de `period_data.json` |
| `BITACORA_DB_URL` | Base `bitacora`; sin ella se apagan cargas, campañas nuevas y captura administrativa |
| `BITACORA_COPY_PATH` | Copia local de la bitácora que deja el cron |
| `BITACORA_CERRADO_HASTA_MES` | Meses cerrados de línea base |
| `BITACORA_WATCH` / `_SEG` (300) / `_HORAS` ("6-22") | Vigía de cambios en SharePoint (`off` lo apaga) |
| `ACTUALIZAR_AHORA_SEG` (120) | Espera entre usos de «Actualizar datos ahora» (0 la quita) |
| `EVIDENCIA_DB_URL`, `RETROS_DB_URL`, `RETROS_ORIGEN_URL` | Bases de evidencia y retros; sin ellas, SQLite en la carpeta de datos |
| `AI_PROVIDER` ("rules") | Proveedor del Asistente de Datos; por omisión reglas, sin IA externa |

**Asistencia y checadas**

| Variable | Para qué |
|---|---|
| `ASISTENCIA_DATA_DIR` | Carpeta de datos de asistencia |
| `ASISTENCIA_CAMPANAS` ("conekta") | Campañas con asistencia desde archivo |
| `ASISTENCIA_API_TOKEN` / `_URL` / `_EMPRESA` | Conexión con la API del checador |
| `ASISTENCIA_API_SYNC` (1) | 0 = no arrancar el hilo de sincronización |
| `ASISTENCIA_API_RESPETAR_HORARIO` (1) | 0 = llamar a cualquier hora |
| `ASISTENCIA_API_FINDE` (1) / `_FINDE_HORAS` ("7-23") / `_FINDE_SIEMPRE` (1) | Consulta de fines de semana con GP |
| `ASISTENCIA_API_SYNC_SECONDS` (120), `_ASIST_SECONDS` (600), `_LOOKBACK_DIAS` (14), `_BACKFILL_DIAS` (60) | Tiempos de sincronización |
| `ASISTENCIA_EXTRA_TOL_MIN` (15) | Tolerancia de horas extra |
| `ASISTENCIA_RH_EXTRA_OFF_DESDE` | Fecha desde la que RH tiene apagadas las extras (1-oct-2026) |
| `ASISTENCIA_VAC_DIAS` (14) | Días naturales de anticipación para vacaciones |
| `ASISTENCIA_RESTRINGIR_SUPERVISOR` | `off` = cualquier supervisor modifica cualquier campaña |
| `ASISTENCIA_SUPERVISORES_<CAMPAÑA>` | Supervisores de esa campaña (nombres o correos) |
| `ASISTENCIA_NOTIFY_TO` | Destinatarios de avisos (Ramsés y Jeremy) |
| `ASISTENCIA_POLL_SECONDS` (1.0) | Revisión de versión del stream |
| `RETRO_DESDE` (2026-11-02), `RETRO_AVISO_HORAS` (48), `RETRO_AVISO` (`off` apaga el correo) | Retros de asistencia |
| `VACACIONES_DIAS_CUENTAN` ("0,1,2,3,4"), `VACACIONES_SALDOS_SEMILLA` | Saldos de vacaciones |

**Auxiliares y guardia**

| Variable | Para qué |
|---|---|
| `AUXILIARES_GAP_SEG` (180), `AUXILIARES_GAP_AUSENTE_SEG` (7200) | Desconexión en línea y en estados declarados |
| `AUXILIARES_LIM_COMIDA` (60), `AUXILIARES_LIM_PERSONAL` (15) | Límites en minutos |
| `AUXILIARES_AVISO_COMIDA` (10), `AUXILIARES_AVISO_PERSONAL` (3) | Minutos de aviso previo |
| `AUXILIARES_SITE_EXIGE_CHECADA` (1) | 0 = Site no exige checada |
| `AUXILIARES_HOME_PROGRAMADO` (1) | 0 = Home libre |
| `AUXILIARES_HOME_EVIDENCIA` (1) | Foto y ubicación en Home |
| `GUARDIA_CAMPANA` ("conekta") | Campaña base de Auxiliares y guardia |
| `GUARDIA_RETOS` / `GUARDIA_RETO_METROS` (500) / `GUARDIA_RETO_VENTANA_MIN` (15) / `GUARDIA_RETO_REPROGRAMA_MIN` (10) | Verificaciones de presencia (`GUARDIA_RETOS=off` las apaga) |
| `GUARDIA_PAUSAS` | `off` apaga comida y personal en guardia |
| `GUARDIA_COMIDA_MAX_MIN` (60), `GUARDIA_PERSONAL_MAX_MIN` (15), `GUARDIA_PERSONAL_TOTAL_MIN` (45) | Límites de pausas de guardia |
| `GUARDIA_VIGILANCIA` | `off` apaga correos de guardia |
| `GUARDIA_RETARDO_MIN` (11), `GUARDIA_FALTA_MIN` (60) | Umbrales de guardia |
| `GUARDIA_PUSH_PUBLICA`, `GUARDIA_PUSH_PRIVADA`, `GUARDIA_PUSH_CONTACTO`, `GUARDIA_PUSH` | Avisos push (`GUARDIA_PUSH=off` los apaga) |
| `GUARDIA_DEMO_NUMS`, `GUARDIA_REGLAS`, `GUARDIA_PRUEBA_TODOS_LOS_DIAS` | Cuentas y reglas de demostración y prueba |
| `EVIDENCIA_RETENCION_DIAS` (90) | Plazo de foto y ubicación |

---

## 15. Catálogo de rutas (API)

Todas exigen sesión salvo las pantallas públicas de acceso. Entre paréntesis, quién puede.

**Datos del dash (`/api`)**: `GET /` (dash con datos inyectados), `GET /api/period-data`, `GET /api/period-data/version`, `GET|POST /api/period-data/actualizar` (actualizar ahora, Dirección), `GET /api/pendientes/{campaña}/export` (Excel de pendientes).

**Asistencia (`/api/asistencia/{campaña}`)**: `GET` dataset, `GET /version`, `GET /stream` (SSE), `POST /upload`, `POST /incidencia`, `POST /salida-anticipada`, `POST /export` (Excel), `GET|POST /home` (Home programado), `DELETE` (solo Dirección).

**Checadas (`/api/checadas/{campaña}`)**: `GET`, `GET /estado`, `GET /diagnostico` (Dirección), `POST /autorizar` (horas extra), `POST /guardia/eliminar`, `POST /guardia/corregir`.

**Vacaciones y récord del agente**: `GET /api/agente/registro`, `GET|POST /api/agente/vacaciones`, `POST /api/agente/vacaciones/{id}/cancelar`; para supervisores `GET /api/vacaciones/avisos`, `GET /api/vacaciones/{campaña}/{id}/previa`, `POST /api/vacaciones/{campaña}/{id}/autorizar|rechazar`; saldos `GET|POST /api/vacaciones/saldos`, `GET /api/vacaciones/saldos/{campaña}`.

**Auxiliares**: pantalla `GET /auxiliares` y manifiesto; del agente `GET /api/auxiliares/yo`, `POST /iniciar`, `/estado`, `/finalizar`, `/reto`, `/salir`, `/latido`; del supervisor `GET /api/auxiliares/{campaña}/hoy|dia|mes`, `GET /api/auxiliares/en-vivo` (Dirección), `GET /api/auxiliares/avisos` (excesos).

**Guardia de fin de semana**: pantalla `GET /guardia`; `POST /api/guardia/alta|entrar|olvide|salir-sesion|cambiar`, `GET /api/guardia/estado`, `POST /modalidad|entrada|latido|salida|reto`, `POST /pausa/{iniciar|terminar}`; push `GET /push/clave`, `POST /push/suscribir|baja|prueba`; administración (Dirección) `GET /api/guardia/admin/cuentas`, `POST /admin/releer`, `POST /admin/{aprobar|rechazar|restablecer|desbloquear|baja}`.

**Bitácora y cargas (`/api/bitacora`)**: `GET /estado`, `POST /cargas/leer|revisar|confirmar`, `GET /historial` (Jeremy), `POST /lotes/{id}/deshacer`, migración `GET /migracion`, `POST /migracion/revisar|ejecutar|fuente`, `GET /altas`, cierres `GET|POST /cierres`, `DELETE /cierres/{mes}`, plantilla contratada `GET|POST /plantilla`, retros `GET|POST /retros`, `PUT /retros/{id}`, `POST /retros/{id}/anular|restaurar`, `POST /retros/descartar`, `POST /retros/pendientes`.

**Captura administrativa (`/api/bitacora/admin`)**: `GET /estado`, `POST /prefactura/leer`, `/facturacion`, `/otros-costos`, `/asignaciones`, `/licencia`, `/contrato`.

**Campañas y personal (`/api/campanas`)**: `GET /` (campañas, quién crea), `GET /headcount`, `GET /lideres`, `GET /plantilla.xlsx`, `GET /{slug}/personal`, `POST /leer|revisar|confirmar`, `POST /{slug}/deshacer|baja|reactivar|editar|config`, `POST /lideres/alta|baja|editar|campana|reactivar`, `POST /permisos/retros`, y las rutas de Conekta `GET /conekta/personal`, `POST /conekta/editar|baja|reactivar`.

---

## 16. Dónde se guarda cada cosa

| Dato | Lugar |
|---|---|
| Bitácora de operación | Excel en SharePoint → copia local → `period_data.json` |
| Cargas, campañas, personal, bajas, retros, captura administrativa, cierres, configuración | Base `bitacora` (`dash_lote`, `dash_fila`, `dash_config`, `dash_retro`) |
| Asistencia por campaña | `data/asistencia/<campaña>.json` más `.version`, `.log.jsonl` y copia de los archivos subidos (últimas 30) |
| Vacaciones solicitadas | `data/asistencia/<campaña>.vacaciones.json` |
| Home programado | `data/asistencia/<campaña>.home.json` |
| Saldos de vacaciones | `data/asistencia/saldos/saldos.json` (semilla de respaldo con el parche) |
| Checadas sincronizadas, autorizaciones de extras, estado de la sync | `data/asistencia/checadas/<campaña>.json`, `.auth.json`, `.status.json`, `.log.jsonl` |
| Modalidad casa u oficina de guardia | JSON en la carpeta de datos |
| Avisos de guardia ya enviados | `guardia_avisos.json` |
| Auxiliares, guardias, evidencia, pausas, cuentas locales, suscripciones push | Base de evidencia: `aux_evento`, `guardia_registro`, `guardia_evidencia`, `guardia_pausa`, `guardia_cuenta`, `guardia_push` |
| Estado de leído de la campanita | Navegador de cada persona (`localStorage`) |

---

## 17. Límites conocidos y pendientes

- **Entra ID «Asignación requerida»:** pendiente con TI (sección 13).
- **KPIs, Calidad y Producción por campaña nueva** («rompecabezas»): hoy solo Conekta los tiene completos; las campañas nuevas cuentan con Equipo, Asistencia, Auxiliares e Historial.
- **Saldos de vacaciones:** no crecen solos con aniversarios; falta comparar `VACACIONES_INO.xlsx` contra la plantilla del dash (por ejemplo, el No. 90311 aparece duplicado).
- **Paridad del récord del agente:** el récord del agente y el del supervisor usan la misma regla, pero falta una comparación con datos reales completa.
- **Limitación de la campanita:** los avisos de comida y baño y la bandeja de vacaciones llegan a la campanita del dash, no al celular del supervisor; los excesos de «ayer» no cubren el fin de semana anterior a un lunes.
- **Celdas de puesto vacías** en la hoja Agentes no cuentan como «retirado» al decidir supervisores (no se distinguen de «la hoja no dice nada»).
- **Renglones del Excel corregidos desde el dash** pueden duplicarse si luego se editan a mano en el Excel; la plantilla del contrato no se sincroniza con `plantilla_contratada`.
- **Checadas:** el nombre de los campos de la API sigue la referencia de TI del 20-oct-2026; si cambia el `openapi.json` solo se ajusta `checadas/mapping.py`.
- **Pruebas locales:** la copia de trabajo no tiene salida a Microsoft ni al checador, y el envío de correo y el cliente de checadas son stubs. Los parches se prueban con datos simulados y la verificación real ocurre en el servidor de Ángel (por eso cada LEEME trae una sección «Cómo probar tras instalar»).
- Pendientes sin fecha: regenerar la minuta de Conekta para Vero (opcional), foto de Zendesk, «usuario maestro».
- Operativos tras instalar 18.27 y 18.28: reactivar a Angel Gael (IR Leads, 90390) y reintentar la baja de Rodrigo (88514); los supervisores deben programar Home antes de instalar el 18.28.

---

## 18. Historia de parches 18.x (resumen)

| Parche | Qué trajo |
|---|---|
| 18.5 | Campañas como dato: «Nueva campaña» con layout de personal |
| 18.6 | Rol y posición separados; permisos por rol |
| 18.8 | Accesos de agentes dentro del dash; restablecer contraseña por aprobación de Dirección |
| 18.9, 18.10 | Retros de campañas y ajustes de producción |
| 18.11, 18.11.1 | Equipo de Conekta con el mismo panel (alta, baja, lápiz) |
| 18.12 | Edición de nombre y número con alias; cambio de campaña; «Revisar biométrico» |
| 18.13, 18.14 | Acceso automático como Supervisor del personal capturado; conexión de guardia en celular vs. computadora |
| 18.15 | Reingreso de bajas, eliminar campañas, formatos con el nombre de la campaña |
| 18.16 | Liderazgo: baja y lápiz para todos, asignar campaña |
| 18.17 | Retros de asistencia de Team Leaders y Supervisores |
| 18.18 | Botón «Actualizar datos ahora» |
| 18.19 | Migración a la base, última carga manda, fuente excel/base |
| 18.20 | Retro de calidad cuenta en el porcentaje |
| 18.21 | Captura administrativa: Facturación, Licencias y Equipo, Otros costos, Rentabilidad y Contrato |
| 18.22 | Ajustes incluidos en el acumulado 18.18–18.24 (detalle en su LEEME) |
| 18.23 | El recálculo tolera cifras escritas como texto |
| 18.24 | Récord del agente y vacaciones (solicitar → autorizar) |
| 18.25 | Límites y avisos de Comida y Personal |
| 18.26 | Respuesta Final en horas, campanita solo operativa para Supervisor, excesos de ayer, plantilla vigente en Asistencia |
| 18.27 | Mi asistencia cuadra con el checador, Site exige checador en todas las campañas, Reactivar, Headcount y En vivo, auxiliar que no se pierde al bloquear equipo, «Activar avisos» |
| 18.28 | Saldos de vacaciones, Home programado, campanita que se limpia, récord igual para agente y supervisor, nombres sincronizados, Equipo siempre al día |
| 18.29 | Tickets Diarios con el layout de Conekta (en el Excel y en Cargar datos; 1ª Respuesta y Respuesta Final salen de los tickets), Pendientes sin el «uno de más», «Mi día» vacío en Home office, fecha de corte al cargar vacaciones, récord del agente igual al panel del supervisor |
