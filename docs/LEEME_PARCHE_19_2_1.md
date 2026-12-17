# Parche 19.2.1 (incluye todo el 19.2.0 y el 19.1.4)

Reemplaza al 19.2.0: mismo contenido, con las correcciones de hoy y una comprobación de versión.

## Qué trae
- Portal del agente (Conekta): **Mis pendientes** (switch Registro/Pendientes dentro de «Mis tickets») y **Mis KPIs** (pestaña propia), con datos reales de la bitácora. La pestaña y el switch siempre se ven; si algo falla, avisan por qué.
- Lo que marca el agente cuenta en Pendientes y Producción al siguiente refresco; el libro de SharePoint no se toca.
- **Historial de cargas de Conekta:** Jeremy, Ramsés, Mariana y Adrián ven las descargas «Bitácora de tickets de los agentes» y «Lo que marcaron los agentes en Mis pendientes». (Lista cambiable con la variable `PENDIENTES_CIERRES_CORREOS`.)
- Ficha de incidencias de asistencia (19.1.4).
- `GET /api/version` (sin sesión) devuelve la versión que corre. Y el portal del agente muestra «Versión 19.2.1» al pie.

## Cómo instalar
1. Descomprimir el zip dentro de la carpeta `backend` del sitio, **sobrescribiendo** (las rutas del zip son relativas a `backend/`).
2. **Reiniciar el sitio / reciclar el application pool en IIS.** Sin reinicio, los cambios de Python no cargan.
3. Si ya había instalado un 19.2.0, este lo reemplaza (incluso `tests/test_parche_19_2_0.py`).

## Cómo comprobar que quedó
- Abrir `https://<sitio>/api/version`: debe responder `{"parche":"19.2.1",...}`. Si da «Not Found», los archivos no se copiaron donde corre el sitio o no se reinició.
- Portal del agente: al pie dice «Versión 19.2.1» (recargar con Ctrl+F5).
- Dashboard como Jeremy/Ramsés/Mariana/Adrián: Conekta → Historial de cargas → dos tarjetas de descarga.

## Archivos
`app/asistencia/registro.py`, `app/asistencia/store.py`, `app/routers/asistencia.py`, `app/routers/auxiliares.py`, `app/routers/bitacora.py`, `app/auxiliares/pendientes.py` (nuevo), `app/data/pendientes_export.py`, `app/data/pipeline.py`, `app/frontend/dashboard.html`, `app/frontend/auxiliares.html`, `tests/test_parche_19_0_5.py`, `tests/test_parche_19_1_4.py`, `tests/test_parche_19_2_0.py`.

Sin SQL ni tablas nuevas (la app crea sola `auxiliares_pendientes.json` en `ASISTENCIA_DATA_DIR`).

## Marcha atrás
Reponer los archivos del 19.1.3 y borrar `app/auxiliares/pendientes.py` y `tests/test_parche_19_2_0.py`.
