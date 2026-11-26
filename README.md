# Intranet-V3 · Módulo Dashboard Operativo Inovitz

Código del Dashboard Operativo Inovitz (parche 18.28, corte 24-nov-2026), preparado para que el equipo de desarrollo integre las partes que necesite en la plataforma de la empresa.

La referencia completa de lo que hace (vistas, perfiles, reglas de asistencia, rutas, variables y almacenamiento) está en [`docs/DASH_INOVITZ_TODO_LO_QUE_CONTIENE.md`](docs/DASH_INOVITZ_TODO_LO_QUE_CONTIENE.md). Las notas del último parche están en [`docs/LEEME_PARCHE_18_28.md`](docs/LEEME_PARCHE_18_28.md).

## Estructura

```
backend/
  app/
    main.py              punto de entrada FastAPI
    config.py            configuración (todo lo sensible por variables de entorno)
    access/              perfiles: Dirección, Supervisor, Agente
    asistencia/          reglas de asistencia, vacaciones, saldos, Home programado
    auxiliares/          checador del agente (estados, límites, roster)
    guardias/            guardia de fin de semana, evidencia, retos, push
    checadas/            sincronización con la API del biométrico
    bitacora/            cargas por plantilla, retros, captura administrativa
    campanas/            campañas, personal, Headcount
    cron/                actualización por hora y vigía de la bitácora
    data/                pipeline de KPIs, Calidad, Producción, Pendientes
    graph/               lectura de la bitácora en SharePoint (Microsoft Graph)
    notify/              correos automáticos
    routers/             rutas de la API
    frontend/            dashboard.html, auxiliares.html, guardia.html, login.html, sw.js
  tests/                 pruebas (pytest)
  requirements.txt
  .env.example
docs/
```

## Cómo correrlo

```bash
cd backend
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # llenar con valores propios
uvicorn app.main:app --reload
pytest tests
```

## Importante antes de integrar

- **Esta copia está incompleta a propósito.** `app/checadas/client.py` y `app/notify/mailer.py` son stubs (no llaman a la API del biométrico ni envían correo). El Asistente de Datos (`app/ai/`) no viene en esta copia. En producción esos archivos son distintos; no sobrescribir los del servidor con estos.
- **Pruebas:** con `SESSION_SECRET` definido, 545 pasan. Fallan 6 pruebas de envío de correo (por el stub de `mailer`) y 5 módulos de prueba no cargan por archivos que solo existen en el servidor; es lo esperado en esta copia.
- **No hay datos reales.** Se excluyeron `.env`, los saldos de vacaciones de RH (`saldos_semilla.json`), `period_data.json`, bases SQLite y cualquier dato de personal o evidencia. La aplicación arranca sin ellos.
- **Sin secretos en el código.** Client Secret de Entra ID, token del checador, claves VAPID y de sesión viven en variables de entorno (ver `.env.example` y la sección 14 del documento de referencia).
- El inicio de sesión depende de Microsoft Entra ID de GrupoCSI y la bitácora de operación, de SharePoint (Graph); fuera de ese entorno hay que sustituir esas dos piezas.
- Los permisos (Dirección, Supervisor, Agente) los aplica el servidor, no solo la pantalla: al integrar, conservar `app/access/profiles.py` y las dependencias de sesión de los routers.
