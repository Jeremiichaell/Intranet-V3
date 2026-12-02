import json
import os

from fastapi import APIRouter, HTTPException, Request

from app.access.profiles import Perfil

router = APIRouter(prefix="/api", tags=["dashboard"])

# Ruta donde el cron diario (app/cron/daily_refresh.py) deja el JSON ya
# recalculado. Configurable por si el despliegue real usa otra ruta.
PERIOD_DATA_PATH = os.environ.get(
    "PERIOD_DATA_PATH",
    "/home/claude/dashboard-inovtiz/backend/data/period_data.json",
)

# Ronda (25-sep-2026): resuelto -- "Rentabilidad y Contrato" ya tenía su propia pestaña en la
# bitácora ("Rentabilidad y Contrato"), solo que nunca se había conectado al pipeline; ahora
# build_period_data() (ver app/data/pipeline.py, build_rentabilidad_period()) la deja en un
# campo propio y limpio, 'rentabilidad', dentro de cada periodo tipo 'mes'. Esto SÍ es el punto
# real de seguridad: un Supervisor nunca recibe esta llave en la respuesta del servidor, no solo
# se oculta con CSS del lado del navegador.
# Ronda (24-oct-2026, pedido de Jeremy): el Supervisor solo ve lo operativo (KPIs, Calidad, Producción,
# Pendientes y Asistencia). Lo administrativo -- Licencias y Equipo, Finanzas, Rentabilidad y Contrato -- es
# solo para Dirección. Llaves del periodo que alimentan esas 3 pestañas: licencias (Licencias y Equipo),
# facturacion y otros_costos (Finanzas), rentabilidad (Rentabilidad y Contrato).
SUPERVISOR_HIDDEN_KEYS: list = ["rentabilidad", "licencias", "facturacion", "otros_costos"]
INTERNAL_KEYS = ("agentes_numeros",)


def _load_period_data() -> dict:
    if not os.path.exists(PERIOD_DATA_PATH):
        raise HTTPException(
            status_code=503,
            detail=(
                "Todavía no hay datos generados (el cron diario no ha corrido en este "
                f"servidor, o PERIOD_DATA_PATH está mal configurado: {PERIOD_DATA_PATH})."
            ),
        )
    from app.campanas import conekta                    # con las ediciones y bajas del equipo de Conekta (Equipo) encima
    return conekta.cargar_json(PERIOD_DATA_PATH)


def _require_session(request: Request) -> dict:
    if "correo" not in request.session:
        raise HTTPException(status_code=401, detail="Sin sesión iniciada.")
    # Perfil Agente (28-oct-2026): entra solo a su pantalla de registro de guardia (/guardia). Ningún dato del dashboard,
    # de asistencia, de checadas ni del asistente es para él; el bloqueo está aquí, en el servidor, no solo oculto en pantalla.
    if request.session.get("perfil") == "Agente":
        raise HTTPException(status_code=403, detail="Tu perfil solo permite registrar tu guardia de fin de semana.")
    return request.session


def get_period_payload_for_profile(perfil: Perfil, periodo: str = None) -> dict:
    """
    Arma el mismo payload que sirve GET /api/period-data, ya filtrado por
    perfil (SUPERVISOR_HIDDEN_KEYS). Función compartida para que la ruta que
    sirve el frontend real ("/", ver app/routers/frontend.py) y este endpoint
    JSON usen exactamente la misma lógica de filtrado -- nunca se debe
    duplicar el criterio de qué le llega a un Supervisor.

    Lanza HTTPException igual que el endpoint (503 sin datos, 404 si el
    periodo pedido no existe).
    """
    data = _load_period_data()
    periods = data.get("periods", {})

    if periodo:
        if periodo not in periods:
            raise HTTPException(status_code=404, detail=f"No hay datos para el periodo {periodo!r}.")
        payload = {"rango": data.get("rango"), "periods": {periodo: periods[periodo]}}
    else:
        payload = data

    # Campos de uso interno del servidor (no son para el navegador de nadie): el filtro de personal de la API de asistencia.
    payload = {k: v for k, v in payload.items() if k not in INTERNAL_KEYS}
    # El No. de Empleado (PIN del biométrico) tampoco viaja al navegador: los horarios se cruzan por nombre.
    # El horario de quienes no son del equipo operativo (líder de proyecto y supervisor) tampoco sale del servidor (el filtro ya no es solo de pantalla).
    if payload.get("agentes_horarios"):
        from app.guardias import agentes as _ag
        payload["agentes_horarios"] = [{k: v for k, v in h.items() if k != "num"} for h in payload["agentes_horarios"]
                                       if _ag.es_elegible(h.get("nombre"))]

    return filter_payload_for_profile(payload, perfil)


def filter_payload_for_profile(payload: dict, perfil: Perfil) -> dict:
    """
    Quita de cada periodo las llaves que el perfil no debe recibir (SUPERVISOR_HIDDEN_KEYS para el
    Supervisor; Dirección lo recibe completo). No modifica el original. Es el único lugar donde se decide
    qué datos salen del servidor: lo usan el JSON, el HTML que se sirve y el asistente de datos.
    """
    if perfil != Perfil.SUPERVISOR:
        return payload
    out = dict(payload)
    out["periods"] = {
        k: {kk: vv for kk, vv in p.items() if kk not in SUPERVISOR_HIDDEN_KEYS}
        for k, p in payload.get("periods", {}).items()
    }
    return out


def data_version() -> str:
    """Identifica la versión del archivo de datos (cambia cada vez que el proceso de actualización lo reemplaza)."""
    try:
        return str(os.stat(PERIOD_DATA_PATH).st_mtime_ns)
    except OSError:
        return ""


@router.get("/period-data/version")
def get_period_data_version(request: Request):
    """Para que el navegador sepa si hay datos más nuevos que los que cargó la página (el proceso corre cada hora)."""
    _require_session(request)
    return {"version": data_version()}


def _direccion(request: Request) -> dict:
    s = _require_session(request)
    if s.get("perfil") != Perfil.DIRECCION.value:
        raise HTTPException(status_code=403, detail="Solo Dirección puede actualizar los datos en este momento.")
    return s


@router.get("/period-data/actualizar")
def estado_actualizacion(request: Request):
    """Parche 18.18: ¿sigue corriendo la actualización pedida y cuánto falta para poder pedir otra? (solo Dirección)"""
    _direccion(request)
    from app.cron import ahora
    return ahora.estado(data_version())


@router.post("/period-data/actualizar", status_code=202)
def actualizar_ahora(request: Request):
    """Parche 18.18: Dirección pide la actualización de datos sin esperar a la de cada hora. Una a la vez y con espera entre usos."""
    s = _direccion(request)
    from app.cron import ahora
    r = ahora.pedir(str(s.get("correo") or ""))
    if r["estado"] == "en_curso":
        raise HTTPException(status_code=409, detail="Ya se está actualizando. Espera a que termine.")
    if r["estado"] == "espera":
        raise HTTPException(status_code=429, detail="Se pidió hace poco. Puedes volver a pedirla en %d s." % r["espera"], headers={"Retry-After": str(r["espera"])})
    return {"ok": True, "estado": "iniciada", "version": data_version()}


@router.get("/period-data")
def get_period_data(request: Request, periodo: str = None):
    session = _require_session(request)
    perfil = Perfil(session["perfil"])
    return get_period_payload_for_profile(perfil, periodo)


@router.get("/pendientes/{campana}/export")
def exportar_pendientes(campana: str, request: Request, corte: str = None, asig: str = None, actual: int = 0):
    """Excel con los tickets pendientes de la bitácora al corte pedido (por omisión, el último día con datos). Lo pueden bajar
    Supervisor y Dirección (la pestaña Pendientes es operativa). Se arma aquí con la copia de la bitácora que deja el proceso de
    actualización; el navegador nunca recibe la lista de folios hasta que se pide el archivo."""
    import io
    import logging
    from datetime import date, datetime
    from zoneinfo import ZoneInfo

    import openpyxl
    from fastapi.responses import StreamingResponse

    from app.data import pendientes_export as X

    session = _require_session(request)
    if campana != "conekta":
        raise HTTPException(status_code=404, detail="Por ahora la descarga solo existe para Conekta.")
    ruta = X.bitacora_copy_path()
    if not os.path.exists(ruta):
        raise HTTPException(status_code=503, detail="Todavía no hay una copia de la bitácora en el servidor (se crea en la siguiente actualización).")
    try:
        wb = None
        tk = X.tickets_efectivos(ruta)          # copia de la bitácora + lo cargado desde el dashboard (o la base, si ya es la fuente)
        ultimo = X.ultimo_dia_con_datos(wb, tk)
        try:
            dia = date.fromisoformat(corte) if corte else ultimo
        except ValueError:
            raise HTTPException(status_code=400, detail="El corte debe ser una fecha AAAA-MM-DD.")
        dia = min(dia, ultimo)
        detalle = X.pendientes_detalle(wb, dia, tk, asig=asig, actual=bool(actual) or bool(asig))
    finally:
        wb = None
    logging.getLogger("pendientes").info("Descarga de pendientes: %s, corte %s", session.get("correo"), dia.isoformat())
    contenido = X.construir_xlsx(detalle, datetime.now(ZoneInfo("America/Mexico_City")))
    nombre = "Pendientes_Conekta_%s%s.xlsx" % (dia.isoformat(), ("_" + asig) if asig else "")
    return StreamingResponse(
        io.BytesIO(contenido),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="%s"' % nombre, "Cache-Control": "no-store"},
    )
