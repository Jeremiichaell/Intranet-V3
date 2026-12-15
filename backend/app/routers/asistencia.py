"""
Endpoints de Asistencia y descansos (carga del Excel + actualización en tiempo real).

  GET    /api/asistencia/{campana}          dataset actual (o {"dataset": null} si aún no hay)
  POST   /api/asistencia/{campana}/upload   sube .xlsx/.csv (multipart, campo "archivo"); ?modo=sumar|reemplazar
  POST   /api/asistencia/{campana}/incidencia  el supervisor registra o quita una incidencia (descanso, vacaciones, incapacidad,
                                            falta justificada/injustificada) de uno o varios agentes en un rango de días
  POST   /api/asistencia/{campana}/export   Excel del histórico de un periodo (filas armadas por el navegador; Supervisor y Dirección)
  DELETE /api/asistencia/{campana}          quita todos los datos (solo Dirección)
  GET    /api/asistencia/{campana}/version  {"version": N} — para el respaldo por sondeo
  GET    /api/asistencia/{campana}/stream   Server-Sent Events: avisa en cuanto cambia la versión

Permisos: cualquier sesión válida puede LEER; subir lo pueden Supervisor y Dirección (los dos
perfiles que existen hoy); quitar datos solo Dirección. Para el Supervisor de una campaña ajena
habría que agregar un filtro por campaña en perfiles — hoy no existe esa dimensión.

Tiempo real: el stream no empuja los datos, solo avisa "hay versión N"; el navegador vuelve a
pedir GET /api/asistencia/{campana}. Así funciona igual con varios workers (cada conexión
revisa el número de versión en disco cada ~1 s) y el payload viaja por la misma ruta con
permisos de siempre. Detrás de nginx: proxy_buffering off (la ruta ya manda X-Accel-Buffering: no).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import time
from typing import AsyncIterator, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from app.access.profiles import Perfil
from app.asistencia import export as xl, extemporaneo, home, parser, permisos, store
from app.notify import asistencia as notify_asistencia
from app.routers.dashboard import _require_session

log = logging.getLogger("asistencia")


def _solo_direccion_en_lider(request: Request) -> None:
    """«Liderazgo y administración»: Dirección lo maneja todo. El Supervisor (parche 19.0.3) solo la VE (lecturas) y pide sus propias vacaciones (POST /incidencia, que
    revisa que sea el código V y su propio nombre). Cualquier otra escritura es solo de Dirección."""
    if request.path_params.get("campana") != "lider":
        return
    perfil = request.session.get("perfil")
    if perfil == Perfil.DIRECCION.value:
        return
    if perfil == Perfil.SUPERVISOR.value and (request.method == "GET" or request.url.path.endswith("/incidencia")):
        return
    raise HTTPException(status_code=403, detail="Liderazgo y administración solo lo maneja Dirección.")


router = APIRouter(prefix="/api/asistencia", tags=["asistencia"], dependencies=[Depends(_solo_direccion_en_lider)])

# Campañas con asistencia habilitada (por ahora solo Conekta). Se amplía por entorno sin tocar código:
#   ASISTENCIA_CAMPANAS=conekta,getnet
def _campanas() -> set:
    """Las de ASISTENCIA_CAMPANAS más las campañas dadas de alta desde el dashboard («Nueva campaña»): esas llevan su asistencia por carga/captura;
    la sincronización del biométrico sigue siendo solo para las de ASISTENCIA_CAMPANAS (app/checadas/sync.py)."""
    base = {c.strip() for c in os.environ.get("ASISTENCIA_CAMPANAS", "conekta").split(",") if c.strip()}
    try:
        from app.campanas import store as campanas_store
        extra = set(campanas_store.definidas())
        if campanas_store.activo():
            extra.add(campanas_store.LIDER)                                        # «Liderazgo y administración» (solo Dirección: ver _solo_direccion_en_lider)
        return base | extra
    except Exception:                                                              # noqa: BLE001
        return base


POLL_SECONDS = float(os.environ.get("ASISTENCIA_POLL_SECONDS", "1.0"))
PING_SECONDS = 15.0


def _check_camp(campana: str) -> None:
    if campana not in _campanas():
        raise HTTPException(status_code=404, detail="Campaña sin asistencia habilitada.")


def _perfil(session: dict) -> Perfil:
    try:
        return Perfil(session["perfil"])
    except Exception:
        raise HTTPException(status_code=403, detail="Perfil de sesión inválido.")


def _who(session: dict) -> str:
    return session.get("correo") or "desconocido"


def _exigir_supervisor_de(campana: str, session: dict) -> None:
    """Un Supervisor solo modifica la campaña que supervisa (ver asistencia/permisos.py); Dirección, todas."""
    if not permisos.puede_modificar(campana, session):
        raise HTTPException(status_code=403, detail="Solo el supervisor de esta campaña (o Dirección) puede modificar su asistencia.")


def _public(ds: Optional[dict], campana: str, session: Optional[dict] = None) -> dict:
    """Lo que viaja al navegador: el dataset sin el campo interno `updated_by` (queda en la bitácora del servidor).
    Sin dataset (nunca se subió, o Dirección lo quitó) igual se informa la versión actual, para que el navegador no
    crea que sigue desactualizado."""
    extra = {"puede_editar": False} if (session is not None and not permisos.puede_modificar(campana, session)) else {}      # solo se avisa cuando NO puede (así las respuestas de siempre no cambian)
    if ds is None:
        return {"version": store.version(campana), "dataset": None, **extra}
    out = {k: v for k, v in ds.items() if k != "updated_by"}
    return {"version": ds.get("version", 0), "dataset": out, **extra}


_SANA = {"t": -1e9}


def _sana_nombres(campana: str) -> None:
    """Parche 18.28: si alguien de Conekta cambió de nombre en Equipo, lo capturado con su nombre de la hoja pasa a su nombre nuevo (una sola vez; nunca tumba la lectura)."""
    if campana != "conekta":
        return
    ahora = time.monotonic()
    if ahora - _SANA["t"] < 60:                                                     # a lo más una revisión por minuto
        return
    _SANA["t"] = ahora
    try:
        from app.campanas import conekta as cnk
        pares = [(p["alias"], p["dn"], str(p["emp"])) for p in cnk.personal() if p.get("alias") and p.get("dn")]
        if pares:
            store.fusionar_nombres(campana, pares, "renombre automático")
    except Exception:                                                              # noqa: BLE001
        log.exception("asistencia %s: no se pudo juntar lo capturado con los nombres nuevos", campana)


@router.get("/{campana}")
def get_asistencia(campana: str, request: Request):
    session = _require_session(request)
    _check_camp(campana)
    _sana_nombres(campana)
    return _public(store.load(campana), campana, session)


@router.get("/{campana}/version")
def get_version(campana: str, request: Request):
    _require_session(request)
    _check_camp(campana)
    return {"version": store.version(campana)}


@router.post("/{campana}/upload")
async def upload(campana: str, request: Request, archivo: UploadFile = File(...), modo: str = Query("sumar")):
    session = _require_session(request)
    _check_camp(campana)
    perfil = _perfil(session)
    if perfil not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede cargar asistencia.")
    _exigir_supervisor_de(campana, session)
    if modo not in ("sumar", "reemplazar"):
        raise HTTPException(status_code=400, detail="modo debe ser 'sumar' o 'reemplazar'.")
    if modo == "reemplazar" and perfil != Perfil.DIRECCION:
        raise HTTPException(status_code=403, detail="Reemplazar todo el historial solo lo puede hacer Dirección.")
    raw = await archivo.read(parser.MAX_UPLOAD_BYTES + 1)
    try:
        ds = await asyncio.to_thread(store.apply_upload, campana, archivo.filename or "archivo", raw, _who(session),
                                     "merge" if modo == "sumar" else "replace")
    except parser.ParseError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log.info("asistencia %s: %s subió %s (v%s)", campana, _who(session), archivo.filename, ds.get("version"))
    return _public(ds, campana)


class IncidenciaIn(BaseModel):
    agentes: List[str] = Field(min_length=1, max_length=store.MAX_AGENTES_INCIDENCIA)
    desde: str = Field(min_length=10, max_length=10)
    hasta: Optional[str] = Field(default=None, min_length=10, max_length=10)
    codigo: Optional[str] = Field(default=None, max_length=8)       # D, V, VU, INCG, BAJA, FJ, FI, G, GP, AM, RM; null = quitar lo capturado
    motivo: Optional[str] = Field(default=None, max_length=300)     # opcional: por qué (IMSS, accidente en el camino…)
    hora_e: Optional[str] = Field(default=None, max_length=5)       # solo guardia (G o GP): HH:MM en que debe presentarse / conectarse
    hora_s: Optional[str] = Field(default=None, max_length=5)


@router.post("/{campana}/incidencia")
async def incidencia(campana: str, body: IncidenciaIn, request: Request, background: BackgroundTasks):
    session = _require_session(request)
    _check_camp(campana)
    if _perfil(session) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede registrar incidencias.")
    if campana == "lider" and _perfil(session) == Perfil.SUPERVISOR:      # parche 19.0.3: el supervisor solo solicita SUS vacaciones (14 días de anticipación, regla de store)
        if body.codigo != "V" or len(body.agentes) != 1 or not permisos.es_propio(session, body.agentes[0]):
            raise HTTPException(status_code=403, detail="En Liderazgo y administración solo puedes solicitar tus propias vacaciones.")
    else:
        _exigir_supervisor_de(campana, session)
    info: dict = {}
    try:
        ds = await asyncio.to_thread(store.apply_incidencia, campana, _who(session), body.agentes, body.desde, body.hasta or body.desde, body.codigo, info,
                                     body.motivo, body.hora_e, body.hora_s, None, str(session.get("nombre") or "").strip() or None)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log.info("asistencia %s: %s registró %s (%s a %s, %d agente(s))", campana, _who(session), body.codigo or "quitar", body.desde, body.hasta or body.desde, len(body.agentes))
    if info:                                                      # hubo un cambio real: aviso por correo a gerencia, sin hacer esperar la respuesta ni depender de que el correo salga
        nombre = session.get("nombre")
        quien = (f"{nombre} · " if nombre else "") + _who(session) + f" · perfil {_perfil(session).value}"     # responsable de la carga, explícito: nombre, correo y perfil
        background.add_task(notify_asistencia.notify, campana, info, quien)
    return _public(ds, campana, session)


class SalidaIn(BaseModel):
    agente: str = Field(min_length=1, max_length=120)
    fecha: str = Field(min_length=10, max_length=10)
    hora_s: Optional[str] = Field(default=None, max_length=5)       # HH:MM real de salida (viene de la checada si existe)
    motivo: Optional[str] = Field(default=None, max_length=300)     # obligatorio al registrar
    horario: Optional[str] = Field(default=None, max_length=40)     # horario programado, solo para el correo y el formato de RH
    quitar: bool = False


@router.post("/{campana}/salida-anticipada")
async def salida_anticipada(campana: str, body: SalidaIn, request: Request, background: BackgroundTasks):
    """Nota de salida anticipada sobre un día de asistencia o retardo (no cambia el código del día). Registrarla avisa por correo a gerencia; quitarla no."""
    session = _require_session(request)
    _check_camp(campana)
    if _perfil(session) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede registrar salidas anticipadas.")
    _exigir_supervisor_de(campana, session)
    info: dict = {}
    try:
        ds = await asyncio.to_thread(store.apply_salida_anticipada, campana, _who(session), body.agente, body.fecha, body.hora_s, body.motivo, body.horario, body.quitar, info)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if info:
        nombre = session.get("nombre")
        quien = (f"{nombre} · " if nombre else "") + _who(session) + f" · perfil {_perfil(session).value}"
        background.add_task(notify_asistencia.notify_salida, campana, info, quien)
    return _public(ds, campana, session)


class FilaExport(BaseModel):
    f: str = Field(min_length=10, max_length=10)                    # fecha AAAA-MM-DD
    a: str = Field(min_length=1, max_length=120)                    # agente
    e: Optional[str] = Field(default="", max_length=8)              # código: A R FJ FI D V INCG G GP (una F de versiones anteriores se lee como FI)
    ent: Optional[str] = Field(default="", max_length=5)
    sal: Optional[str] = Field(default="", max_length=5)
    min: Optional[int] = Field(default=None, ge=0, le=2880)         # minutos en sitio
    ex: Optional[int] = Field(default=None, ge=0, le=2880)          # minutos extra
    inc: Optional[str] = Field(default="", max_length=120)          # incidencia de RH (Falta, Retardo…)
    mot: Optional[str] = Field(default="", max_length=300)          # motivo capturado por el supervisor
    fu: Optional[str] = Field(default="", max_length=12)            # origen: checadas | supervisor | guardia | calculado


class ExportIn(BaseModel):
    desde: str = Field(min_length=10, max_length=10)
    hasta: str = Field(min_length=10, max_length=10)
    filas: List[FilaExport] = Field(max_length=xl.MAX_FILAS)


@router.post("/{campana}/export")
async def export_historico(campana: str, body: ExportIn, request: Request):
    """Excel del histórico de asistencia de un periodo. Las filas salen de lo que el navegador ya muestra; aquí solo se valida y se da formato."""
    session = _require_session(request)
    _check_camp(campana)
    if _perfil(session) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede descargar el histórico de asistencia.")
    _exigir_supervisor_de(campana, session)
    try:
        a, b = dt.date.fromisoformat(body.desde), dt.date.fromisoformat(body.hasta)
    except ValueError:
        raise HTTPException(status_code=400, detail="Fecha inválida (usa AAAA-MM-DD).")
    if b < a or (b - a).days > 400:
        raise HTTPException(status_code=400, detail="El periodo debe ir de una fecha a otra posterior, de máximo 400 días.")
    if any(not (body.desde <= r.f <= body.hasta) for r in body.filas):
        raise HTTPException(status_code=400, detail="Hay filas fuera del periodo.")
    if not body.filas:
        raise HTTPException(status_code=400, detail="No hay asistencia en ese periodo.")
    nombre = session.get("nombre")
    quien = (f"{nombre} · " if nombre else "") + _who(session)
    data = await asyncio.to_thread(xl.construir_xlsx, [r.model_dump() for r in body.filas], body.desde, body.hasta, dt.datetime.now(ZoneInfo("America/Mexico_City")), quien)
    log.info("asistencia %s: %s descargó el histórico %s a %s (%d filas)", campana, _who(session), body.desde, body.hasta, len(body.filas))
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="Asistencia_{campana}_{body.desde}_a_{body.hasta}.xlsx"', "Cache-Control": "no-store"})


@router.delete("/{campana}")
def delete_asistencia(campana: str, request: Request):
    session = _require_session(request)
    _check_camp(campana)
    if _perfil(session) != Perfil.DIRECCION:
        raise HTTPException(status_code=403, detail="Solo Dirección puede quitar los datos de asistencia.")
    store.clear(campana, _who(session))
    return _public(None, campana)


async def sse_events(campana: str, is_disconnected, poll: float = POLL_SECONDS, ping: float = PING_SECONDS,
                     max_events: Optional[int] = None) -> AsyncIterator[str]:
    """Generador SSE. `is_disconnected` es una corrutina (request.is_disconnected). max_events solo para pruebas."""
    sent, last, idle = 0, None, 0.0
    yield "retry: 3000\n\n"
    while True:
        if await is_disconnected():
            return
        v = store.version(campana)
        if v != last:
            last, idle = v, 0.0
            yield f"event: version\ndata: {json.dumps({'version': v})}\n\n"
            sent += 1
            if max_events is not None and sent >= max_events:
                return
        elif idle >= ping:
            idle = 0.0
            yield ": ping\n\n"
        await asyncio.sleep(poll)
        idle += poll


# ---------------------------------------------------------------- Home office programado (parche 18.28)
class HomeIn(BaseModel):
    agentes: List[str] = Field(min_length=1, max_length=store.MAX_AGENTES_INCIDENCIA)
    desde: str = Field(min_length=10, max_length=10)
    hasta: Optional[str] = Field(default=None, min_length=10, max_length=10)
    quitar: bool = False


def _plantilla(campana: str) -> dict:
    from app.auxiliares import roster
    try:
        return roster.plantilla(campana) if campana != "lider" else {}
    except Exception:                                                              # noqa: BLE001
        return {}


@router.get("/{campana}/home")
def home_programado(campana: str, request: Request):
    """Home office programado de hoy en adelante (lo ve el supervisor de la campaña y Dirección)."""
    session = _require_session(request)
    _check_camp(campana)
    if _perfil(session) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no ve el Home office programado.")
    _exigir_supervisor_de(campana, session)
    return {**home.lista(campana), "activo": home.activo(), "hoy": home.hoy_local().isoformat()}


@router.post("/{campana}/home")
async def home_programar(campana: str, body: HomeIn, request: Request):
    session = _require_session(request)
    _check_camp(campana)
    if _perfil(session) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede programar Home office.")
    _exigir_supervisor_de(campana, session)
    try:
        r = await asyncio.to_thread(home.programar, campana, _who(session), body.agentes, body.desde, body.hasta, body.quitar, store.load(campana), _plantilla(campana))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log.info("asistencia %s: %s %s Home office de %s agente(s) (%s a %s)", campana, _who(session), "quitó" if body.quitar else "programó", r["agentes"], body.desde, body.hasta or body.desde)
    return {**r, **home.lista(campana), "activo": home.activo(), "hoy": home.hoy_local().isoformat()}


class ExtIn(BaseModel):
    agentes: List[str] = Field(min_length=1, max_length=store.MAX_AGENTES_INCIDENCIA)
    desde: str = Field(min_length=10, max_length=10)
    hasta: Optional[str] = Field(default=None, min_length=10, max_length=10)
    ini: str = Field(default="", max_length=5)
    fin: str = Field(default="", max_length=5)
    quitar: bool = False
    modo: str = Field(default="presencial", max_length=12)


@router.post("/{campana}/extemporaneo")
async def extemporaneo_programar(campana: str, body: ExtIn, request: Request):
    """Horario extemporáneo de agentes (parche 19.0.7): fuera de su jornada habitual, también el mismo día; quita la FI de ese día."""
    session = _require_session(request)
    _check_camp(campana)
    if campana == "lider" or _perfil(session) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede programar un horario extemporáneo.")
    _exigir_supervisor_de(campana, session)
    try:
        r = await asyncio.to_thread(extemporaneo.programar, campana, _who(session), body.agentes, body.desde, body.hasta, body.ini, body.fin, body.quitar, store.load(campana), _plantilla(campana), None, body.modo)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log.info("asistencia %s: %s %s horario extemporáneo de %s agente(s) (%s a %s)", campana, _who(session), "quitó" if body.quitar else "programó", r["agentes"], body.desde, body.hasta or body.desde)
    return r


@router.get("/{campana}/stream")
async def stream(campana: str, request: Request):
    _require_session(request)
    _check_camp(campana)
    return StreamingResponse(
        sse_events(campana, request.is_disconnected),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )
