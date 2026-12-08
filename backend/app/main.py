"""
Punto de entrada de la aplicación real — Dashboard Operativo Inovitz.

*** Estado honesto de este archivo, 25-sep-2026 ***
Este backend se construyó en un entorno de trabajo sin salida de red hacia
login.microsoftonline.com / graph.microsoft.com (política de la sandbox
donde se escribió, no del servidor real). Por eso:
  - app/data/pipeline.py (el cálculo de KPIs/Calidad/Producción) SÍ se probó
    de verdad, contra el Excel real, y da resultados idénticos al script
    original ya validado.
  - app/access/profiles.py (perfiles) SÍ se probó de verdad.
  - app/ai/rules_fallback.py (Asistente de Datos, Fase 1) SÍ se probó de
    verdad contra datos reales.
  - app/auth/entra.py (login con Entra ID) y app/graph/sharepoint.py (lectura
    del Excel vía Graph API) están escritos siguiendo el patrón oficial de
    MSAL / Graph API, pero NO se pudieron ejecutar ni una sola vez desde
    aquí -- se necesita el servidor real (con salida a internet normal) para
    la primera verificación real. Ver README.md.
  - El filtrado de "Rentabilidad y Contrato" para el perfil Supervisor quedó
    resuelto el 25-sep-2026: esa ficha (y "Licencias y Equipo") YA tenían su
    propia pestaña en la bitácora, con historial real, solo que nunca se
    habían conectado al pipeline -- ver app/data/pipeline.py
    (build_rentabilidad_period() / build_licencias_period()) y
    app/routers/dashboard.py (SUPERVISOR_HIDDEN_KEYS = ["rentabilidad"]).
    Un Supervisor ya NO recibe esa llave en la respuesta del servidor
    (verificado), no solo se le oculta con CSS.
"""
import contextlib

from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

from app.config import config
from app.checadas import sync as checadas_sync
from app.cron import watcher as bitacora_watcher
from app.guardias import vigilancia as guardia_vigilancia
from app.routers import asistencia, asistente, auth, aux_limites, auxiliares, bitacora, campanas, checadas, dashboard, diagnostico, facturas, frontend, guardia, operativo, produccion, vacaciones

@contextlib.asynccontextmanager
async def lifespan(_app):
    # Sincronización con la API de asistencia: solo arranca si hay ASISTENCIA_API_TOKEN (ver app/checadas/sync.py).
    checadas_sync.start_background()
    guardia_vigilancia.start_background()          # avisos por correo de guardias de fin de semana: tarde o sin conectarse
    bitacora_watcher.start_background()            # actualiza los datos en cuanto se mueve la bitácora en SharePoint
    try:
        yield
    finally:
        checadas_sync.stop_background()
        guardia_vigilancia.stop_background()
        bitacora_watcher.stop_background()


app = FastAPI(title="Dashboard Operativo Inovitz — backend", lifespan=lifespan)

if not config.session_secret:
    raise RuntimeError(
        "Falta SESSION_SECRET en el entorno -- genera uno con "
        "`python3 -c \"import secrets; print(secrets.token_hex(32))\"` y "
        "ponlo en el .env del servidor. Nunca uses un valor de ejemplo en producción."
    )

app.add_middleware(SessionMiddleware, secret_key=config.session_secret, https_only=True, same_site="lax")

app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(asistente.router)
app.include_router(diagnostico.router)
app.include_router(asistencia.router)
app.include_router(checadas.router)
app.include_router(guardia.router)
app.include_router(bitacora.router)
app.include_router(campanas.router)
app.include_router(produccion.router)
app.include_router(facturas.router)
app.include_router(auxiliares.router)
app.include_router(aux_limites.router)
app.include_router(operativo.router)
app.include_router(vacaciones.router)
app.include_router(frontend.router)


@app.get("/health")
def health():
    """Endpoint simple para que Ángel/monitoreo confirmen que el proceso está vivo."""
    return {"status": "ok"}
