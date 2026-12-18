"""
Auxiliares (checador Inovitz).

  Agente (sesión local, perfil "Agente"):
    GET  /auxiliares                       pantalla del agente (sin sesión de agente manda a "/")
    GET  /api/auxiliares/yo                su día: estado, tramos, modalidad, checada de hoy
    POST /api/auxiliares/iniciar           {modo: home|ofi, foto?, lat?, lon?, precision?}   Site exige su checada de hoy en el biométrico; Home office de
                                           exige foto y ubicación todos los días (evidencia de la jornada, en la base de las guardias)
    POST /api/auxiliares/estado            {estado, nota?}    en línea | comida | personal | retro | capacitación | reunión | RH | problemas técnicos
    POST /api/auxiliares/finalizar         {foto, lat, lon, precision}   cierra la jornada Home con foto y ubicación (en Site la salida es la checada)
    POST /api/auxiliares/reto              {foto, lat, lon, precision}   responde la verificación aleatoria de presencia (2 por jornada Home, 15 min para responder)
    POST /api/auxiliares/salir             solo Home sin evidencia (jornadas abiertas antes de este cambio); con registro de evidencia usa /finalizar
    POST /api/auxiliares/latido            cada minuto con la pantalla abierta
  Supervisor / Dirección:
    GET  /api/auxiliares/{campana}/hoy             plantilla con sus tramos de hoy (en vivo) y la hora del servidor
    GET  /api/auxiliares/{campana}/dia?fecha=      un día
    GET  /api/auxiliares/{campana}/mes?mes=AAAA-MM los días laborables del mes hasta hoy
Tienen plantilla la campaña definida en GUARDIA_CAMPANA (por omisión conekta) y las dadas de alta desde el dashboard («Nueva campaña», app/campanas); otra responde {"activo": false}.
Cada agente marca en SU campaña (app.campanas.store.campana_de); Site exige la checada del biométrico solo donde el biométrico ya se sincroniza (la campaña de siempre).
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import logging
import os
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from app.access.profiles import Perfil
from app.asistencia import home as home_prog
from app.asistencia import store as astore
from app.auxiliares import limites, roster, store, tickets
from app.campanas import store as campanas_store
from app.checadas import store as cstore
from app.config import config
from app.guardias import agentes, evidencia, pausas, retos
from app.guardias import store as gstore
from app.routers import guardia as g

log = logging.getLogger("auxiliares")
router = APIRouter(tags=["auxiliares"])

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
ESTADOS_AUX = store.ESTADOS
DESDE = "2026-10-01"                                        # el sistema de auxiliares tiene datos desde esta fecha


def _campana() -> str:
    return os.environ.get("GUARDIA_CAMPANA", "conekta")


def _camp_de(num: str) -> str:
    """Campaña de la persona: la dada de alta desde el dashboard («Nueva campaña») o la de siempre."""
    return store.campana_de(num)


def _supervisor(request: Request, camp: str) -> None:
    s = request.session
    if "correo" not in s:
        raise HTTPException(401, "Sin sesión iniciada.")
    if s.get("perfil") not in (Perfil.SUPERVISOR.value, Perfil.DIRECCION.value):
        raise HTTPException(403, "Tu perfil no puede ver Auxiliares.")
    if camp not in campanas_store.slugs_con_auxiliares():
        raise HTTPException(404, detail={"activo": False, "mensaje": "Auxiliares todavía no está disponible en esta campaña."})


VERSION_PARCHE = "19.3.0"


@router.get("/api/version")
def version_del_parche():
    """Sirve para comprobar, sin iniciar sesión, qué parche corre de verdad en el servidor (y que se reinició el sitio). No trae datos de nadie."""
    return {"parche": VERSION_PARCHE, "mis_pendientes": True, "mis_kpis": True, "cierres_de_agentes": True}


@router.get("/auxiliares", response_class=HTMLResponse)
def pantalla(request: Request):
    if request.session.get("perfil") != Perfil.AGENTE.value or not request.session.get("num"):
        return RedirectResponse("/")
    path = os.path.join(os.path.dirname(config.guardia_html_path), "auxiliares.html")
    with open(path, "r", encoding="utf-8") as f:
        return HTMLResponse(f.read(), headers={"Cache-Control": "no-store"})


@router.get("/auxiliares.webmanifest")
def manifiesto():
    """Permite instalar Auxiliares en la pantalla de inicio (en iPhone es requisito para recibir los avisos de verificación). No tiene datos de nadie."""
    return JSONResponse({
        "name": "Inovitz · Mis auxiliares", "short_name": "Inovitz", "start_url": "/auxiliares", "scope": "/", "display": "standalone",
        "background_color": "#eef1f7", "theme_color": "#f45b2e", "lang": "es",
        "icons": [{"src": "/guardia-icono-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/guardia-icono-512.png", "sizes": "512x512", "type": "image/png"}]},
        media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- agente
def _agente_vigente(request: Request) -> Dict[str, Any]:
    """Cuenta local activa (login) Y persona vigente en la plantilla: primero se da de alta a la persona (hoja Agentes o carga del dashboard), después puede
    tener usuario, entrar y marcar. Si la dan de baja de la plantilla, deja de poder marcar aunque su cuenta siga activa."""
    c = g._agente(request)
    m = agentes.vigente(c["num"])
    if m:
        raise HTTPException(status_code=403, detail=m)
    return c


DESAYUNO_ANTES_DE = 11 * 60                                                                         # el desayuno es solo para quienes entran antes de las 11:00


def desayuno_permitido(turno: Any, d: Dict[str, Any]) -> bool:
    """Entran antes de las 11:00: se mide con el inicio de su turno; sin turno registrado, con la hora real en que arrancaron su jornada."""
    import re as _re
    m = _re.match(r"\s*(\d{1,2}):(\d{2})", str(turno or ""))
    entrada = int(m.group(1)) * 60 + int(m.group(2)) if m else ((d.get("segs") or [{}])[0].get("a") if d.get("segs") else None)
    return entrada is None or entrada < DESAYUNO_ANTES_DE


def _yo(c: Dict[str, Any], now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    now = now or store.ahora()
    h = store.hoy(now)
    d = store.dia_de(c["num"], h, now)
    camp = _camp_de(c["num"])
    p = roster.plantilla(camp).get(c["num"]) or {}
    chk = store.checada(c["num"], h)
    loc = store.local(now)
    nombre = (agentes.buscar(c["num"]) or {}).get("nombre") or c["nombre"]               # el de la hoja (apellido paterno, materno, nombres), igual que ve el supervisor
    d.update({
        "nombre": nombre, "saludo": roster.primer_nombre(nombre), "campana": camp, "turno": p.get("tu"), "debe_cambiar": bool(c.get("debe_cambiar")),
        "hoy_texto": f"{DIAS[loc.weekday()].capitalize()} {loc.day} de {MESES[loc.month - 1]} de {loc.year}",
        "fin_de_semana": loc.weekday() >= 5, "checada": None if chk is None else f"{int(chk) // 60:02d}:{int(chk) % 60:02d}",
        "site_exige_checada": store.exige_checada(c["num"]),
        "entrada": (d["segs"][0]["a"] if d["segs"] else None), "limites": limites.para_pantalla()})
    d["desayuno_permitido"] = desayuno_permitido(p.get("tu"), d)
    d["home"] = _home(c["num"])
    d["home_prog"] = _home_prog(c["num"], camp, h)
    d["tickets"] = tickets.para_pantalla(camp, c["num"], now)              # parche 18.30: estado «Con ticket» (solo campañas con la función)
    return d


def _home_prog(num: str, camp: str, hoy: str) -> Dict[str, Any]:
    """Home office programado por el supervisor (parche 18.28): si la regla está activa, si hoy lo tiene programado y los próximos días programados."""
    try:
        act = home_prog.activo()
        return {"activa": act, "hoy": bool(act and _programado_hoy(camp, num, hoy)),
                "proximos": sorted(set(home_prog.proximos(camp, num, 7, dt.date.fromisoformat(hoy)) + _guardia_casa(camp, num, hoy, 7))) if act else []}
    except Exception:                                                         # noqa: BLE001  (la pantalla nunca debe caerse por esto)
        log.exception("auxiliares: Home office programado de %s", num)
        return {"activa": False, "hoy": False, "proximos": []}


def _hhmm(m: Any) -> Optional[str]:
    return None if m is None else f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def _evidencia_inicio(now: Optional[dt.datetime] = None) -> bool:
    """Home office (todos los días, sábado y domingo incluidos) pide foto y ubicación al iniciar y al finalizar, y verificaciones aleatorias en la jornada.
    AUXILIARES_HOME_EVIDENCIA=0 lo apaga."""
    return os.environ.get("AUXILIARES_HOME_EVIDENCIA", "1") != "0"


def _registro_hoy(num: str) -> Optional[Dict[str, Any]]:
    """El registro de evidencia de la jornada Home de hoy (el mismo de las guardias), o None. Nunca lanza."""
    try:
        return gstore.del_dia(num, gstore.ahora())
    except Exception:                                                         # noqa: BLE001
        log.exception("auxiliares: no se pudo leer el registro de evidencia de %s", num)
        return None


def _cerrado(r: Dict[str, Any]) -> bool:
    return r["s"] is not None and not r["estimada"] and not r["en_turno"]


def _home(num: str) -> Dict[str, Any]:
    """Lo que la pantalla necesita de la jornada Home: si pide evidencia, si ya hay registro, su entrada/salida y la verificación pendiente (si hay)."""
    now = store.ahora()
    r = _registro_hoy(num) if _evidencia_inicio(now) else None
    out: Dict[str, Any] = {"evidencia": _evidencia_inicio(now), "registro": bool(r), "entrada": _hhmm(r["e"]) if r else None, "salida": _hhmm(r["s"]) if r and _cerrado(r) else None,
                           "cerrada": bool(r and _cerrado(r)), "reto": None}
    if r and r["en_turno"]:
        try:
            out["reto"] = retos.pendiente_de(num, gstore.ahora())
        except Exception:                                                     # noqa: BLE001  (las verificaciones nunca deben tumbar la pantalla)
            log.exception("auxiliares: no se pudo leer la verificación pendiente de %s", num)
    return out


@router.get("/api/auxiliares/yo")
def yo(request: Request):
    return _yo(_agente_vigente(request))


# ---------------------------------------------------------------- mis pendientes y mis KPIs (parche 19.2.0)
def _con_pendientes(request: Request) -> Dict[str, Any]:
    c = _agente_vigente(request)
    if not tickets.activo(_camp_de(c["num"])):
        raise HTTPException(status_code=404, detail="Esta función no está activa para tu campaña.")
    return c


class MarcaIn(BaseModel):
    folio: str = Field(min_length=1, max_length=40)
    estado: str = Field(min_length=3, max_length=12)
    comentario: str = Field(default="", max_length=1000)


class MarcasIn(BaseModel):
    marcas: list[MarcaIn] = Field(min_length=1, max_length=60)


def _pend(fn, *a):
    from app.auxiliares import pendientes as pend
    try:
        return fn(pend, *a)
    except pend.Error as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/api/auxiliares/mis-pendientes")
def mis_pendientes(request: Request):
    c = _con_pendientes(request)
    return _pend(lambda p, n: p.pendientes(n), c["num"])


@router.post("/api/auxiliares/mis-pendientes/marcar")
def mis_pendientes_marcar(body: MarcasIn, request: Request):
    c = _con_pendientes(request)
    return _pend(lambda p, n, b: p.marcar(n, [{"folio": x.folio, "estado": x.estado, "comentario": x.comentario} for x in b.marcas]), c["num"], body)


@router.get("/api/auxiliares/mis-kpis")
def mis_kpis(request: Request):
    c = _con_pendientes(request)
    return _pend(lambda p, n: p.kpis(n), c["num"])


class EvidenciaOpc(BaseModel):
    foto: Optional[str] = Field(default=None, max_length=900_000)
    lat: Optional[float] = None
    lon: Optional[float] = None
    precision: Optional[float] = None


class IniciarIn(EvidenciaOpc):
    modo: str = Field(min_length=2, max_length=4)


def _evid(body: EvidenciaOpc, para: str):
    """Foto y ubicación validadas; si faltan o no sirven, 400 con un mensaje para la persona."""
    if not body.foto or body.lat is None or body.lon is None:
        raise HTTPException(status_code=400, detail=f"Para {para} toma tu foto y comparte tu ubicación.")
    try:
        f, mime = evidencia.foto(body.foto)
        la, lo, pr = evidencia.ubicacion(body.lat, body.lon, body.precision)
    except evidencia.EvidenciaError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return f, mime, la, lo, pr


class EstadoIn(BaseModel):
    estado: str = Field(min_length=2, max_length=4)
    nota: Optional[str] = Field(default=None, max_length=300)


def _acc(fn, *a, **k):
    try:
        return fn(*a, **k)
    except store.Conflicto as e:
        raise HTTPException(status_code=409, detail=str(e))


def _guardia_casa(camp: str, num: str, desde: str, dias: int = 0) -> list:
    """Fechas (de `desde` a `desde`+`dias`) en que la cuadrícula de Asistencia le marca guardia en casa («G»). Una guardia programada cuenta como Home office
    programado: quien tiene guardia en casa no necesita además que el supervisor le programe el Home office. «GP» (presencial) no cuenta: esa es de oficina."""
    try:
        from app.guardias.vigilancia import _num_de
        fin = (dt.date.fromisoformat(desde) + dt.timedelta(days=dias)).isoformat()
        out = []
        for a in (astore.load(camp) or {}).get("agents", []):
            fs = [f for f, cod in (a.get("days") or {}).items() if cod == "G" and desde <= f <= fin]
            if fs and _num_de(a.get("name", ""), a.get("num", "")) == num:
                out += fs
        return sorted(set(out))
    except Exception:                                                         # noqa: BLE001  (nunca debe tumbar el inicio ni la pantalla)
        log.exception("auxiliares: guardia en casa de %s", num)
        return []


def _programado_hoy(camp: str, num: str, hoy: str) -> bool:
    return home_prog.programado(camp, num, hoy) or bool(_guardia_casa(camp, num, hoy))


@router.post("/api/auxiliares/iniciar")
def iniciar(body: IniciarIn, request: Request):
    c = _agente_vigente(request)
    now = store.ahora()
    creado = False
    camp = _camp_de(c["num"])
    if home_prog.activo() and body.modo in ("home", "ofi"):
        hoy_s = store.hoy(now)
        ya = store.dia_de(c["num"], hoy_s, now)["mod"]
        programado = _programado_hoy(camp, c["num"], hoy_s)
        if body.modo == "home" and not ya and not programado and _registro_hoy(c["num"]) is None:
            raise HTTPException(status_code=409, detail="Hoy no tienes Home office programado. Tu supervisor debe programarlo; mientras tanto checa en el biométrico de la oficina y entra como Site.")
        if body.modo == "ofi" and not ya and programado and store.checada(c["num"], hoy_s) is None:
            raise HTTPException(status_code=409, detail="Tu supervisor programó Home office para hoy. Entra como Home office: te pediremos tu foto y tu ubicación.")
    if body.modo == "home" and _evidencia_inicio(now):
        r = _registro_hoy(c["num"])
        if r is None:
            f, mime, la, lo, pr = _evid(body, "iniciar en Home office")
            try:
                gstore.registrar_entrada(c["num"], c["nombre"], f, mime, la, lo, pr, None, request.headers.get("user-agent", ""), entre_semana=True)
            except gstore.Conflicto as e:
                raise HTTPException(status_code=409, detail=str(e))
            creado = True
            cstore.touch(_camp_de(c["num"]))
        elif _cerrado(r):
            raise HTTPException(status_code=409, detail="Ya finalizaste tu jornada de hoy. Si fue un error, avisa a tu supervisor.")
        else:                                                                 # retoma una jornada abierta: la pantalla estuvo cerrada un rato
            try:
                gstore.latido(c["num"])
            except Exception:                                                 # noqa: BLE001
                log.exception("auxiliares: latido de %s", c["num"])
            r2 = _registro_hoy(c["num"])
            if r2 and r2["estimada"] and not r2["en_turno"] and not _cerrado(r2):
                raise HTTPException(status_code=409, detail="Tu jornada se cerró por inactividad (se registró hasta tu último movimiento). Avisa a tu supervisor para que la revise.")
    try:
        _acc(store.iniciar, _camp_de(c["num"]), c["num"], c["nombre"], body.modo)
    except HTTPException:
        if creado:                                                            # no se pudo abrir la jornada: no deja un registro de entrada huérfano
            try:
                gstore.eliminar_registro(c["num"], store.hoy(now))
            except Exception:                                                 # noqa: BLE001
                log.exception("auxiliares: no se pudo deshacer el registro de entrada de %s", c["num"])
        raise
    log.info("auxiliares: %s inició en %s%s", c["num"], body.modo, " con evidencia" if creado else "")
    return _yo(c)


_PAUSA = {"com": "comida", "des": "personal", "per": "personal"}               # el desayuno pospone la verificación como un tiempo personal (la comida es una sola vez)


def _sincroniza_pausa(num: str, antes: Optional[str], despues: str) -> None:
    """Comida y Personal de Auxiliares son también las pausas de la jornada Home: mientras estén en curso no se pide la verificación (se pospone).
    Solo cuando la jornada tiene registro de evidencia. Si hay una verificación pendiente, primero hay que responderla."""
    r = _registro_hoy(num)
    if not r or not r["en_turno"] or antes == despues:
        return
    if despues in _PAUSA and retos.pendiente_de(num, gstore.ahora()):
        raise HTTPException(status_code=409, detail="Tienes una verificación pendiente: respóndela (foto y ubicación) antes de salir a comer o a tu tiempo personal.")
    try:
        if antes in _PAUSA:
            try:
                pausas.terminar(num, _PAUSA[antes])
            except gstore.Conflicto:
                pass
        if despues in _PAUSA:
            pausas.iniciar(num, _PAUSA[despues])
    except gstore.Conflicto as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/api/auxiliares/estado")
def estado(body: EstadoIn, request: Request):
    c = _agente_vigente(request)
    if body.estado == "tkt":
        raise HTTPException(status_code=409, detail="Para trabajar un ticket usa «Trabajar un ticket» y pega su número.")
    if body.estado == "fac":
        raise HTTPException(status_code=409, detail="«Trabajando» se activa solo al buscar una factura en Facturas.")
    antes = store.dia_de(c["num"], store.hoy())["estado"]
    if body.estado == "des":
        dia = store.dia_de(c["num"], store.hoy())
        if not desayuno_permitido((roster.plantilla(_camp_de(c["num"])).get(c["num"]) or {}).get("tu"), dia):
            raise HTTPException(status_code=409, detail="El desayuno es solo para quienes entran antes de las 11:00.")
    if antes == "fac":
        raise HTTPException(status_code=409, detail="Estás trabajando una factura: finaliza la interacción antes de cambiar de estado.")
    if antes == "tkt":
        raise HTTPException(status_code=409, detail="Tienes tickets trabajando: déjalos en espera, escálalos o ciérralos antes de cambiar de estado.")
    _sincroniza_pausa(c["num"], antes if antes in ESTADOS_AUX else None, body.estado)
    _acc(store.cambiar, c["num"], body.estado, body.nota)
    return _yo(c)


class TicketIn(BaseModel):
    ticket: str = Field(min_length=1, max_length=20)
    sub: Optional[str] = Field(default=None, max_length=300)
    seg: Optional[str] = Field(default=None, max_length=12)


class TicketAccionIn(BaseModel):
    ticket: str = Field(min_length=1, max_length=20)
    accion: str = Field(min_length=3, max_length=10)
    sub: Optional[str] = Field(default=None, max_length=300)
    seg: Optional[str] = Field(default=None, max_length=12)
    llego: Optional[str] = Field(default=None, max_length=5)
    texto: Optional[str] = Field(default=None, max_length=1000)


class TicketParamsIn(BaseModel):
    ambar: Optional[int] = None
    rojo: Optional[int] = None
    tope: Optional[int] = None
    gracia: Optional[int] = None
    pc_meta: Optional[int] = None
    max: Optional[int] = None
    observacion: Optional[bool] = None
    aviso: Optional[str] = None


def _agente_con_tickets(request: Request) -> Dict[str, Any]:
    c = _agente_vigente(request)
    if not tickets.activo(_camp_de(c["num"])):
        raise HTTPException(status_code=409, detail="Trabajar un ticket todavía no está habilitado en tu campaña.")
    return c


@router.post("/api/auxiliares/ticket/iniciar")
def ticket_iniciar(body: TicketIn, request: Request):
    c = _agente_con_tickets(request)
    _acc(tickets.tomar, c["num"], body.ticket, None, body.sub, body.seg)
    return _yo(c)


@router.post("/api/auxiliares/ticket/accion")
def ticket_accion(body: TicketAccionIn, request: Request):
    c = _agente_con_tickets(request)
    _acc(tickets.accion, c["num"], body.ticket, body.accion, None, body.sub, body.seg, body.llego, body.texto)
    return _yo(c)


def _direccion(request: Request) -> None:
    s = request.session
    if "correo" not in s:
        raise HTTPException(401, "Sin sesión iniciada.")
    if s.get("perfil") != Perfil.DIRECCION.value:
        raise HTTPException(403, "Solo Dirección cambia los parámetros de tickets.")


@router.get("/api/auxiliares/tickets/parametros")
def ticket_params(request: Request):
    _direccion(request)
    return {"params": tickets.params(), "campanas": tickets.campanas()}


@router.post("/api/auxiliares/tickets/parametros")
def ticket_params_guardar(body: TicketParamsIn, request: Request):
    _direccion(request)
    try:
        p = tickets.guardar_params(body.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    log.info("auxiliares: %s cambió los parámetros de tickets: %s", request.session.get("correo"), p)
    return {"params": p}


@router.get("/api/auxiliares/{camp}/tickets/ayudas")
def tickets_ayudas(camp: str, request: Request):
    """Quién pulsó la manita (necesito ayuda) y su ticket sigue abierto. Lo consulta el panel del supervisor para la notificación flotante."""
    _supervisor(request, camp)
    if not tickets.activo(camp):
        return {"ayudas": []}
    return {"ayudas": tickets.ayudas(camp)}


@router.get("/api/auxiliares/{camp}/tickets")
def tickets_en_vivo(camp: str, request: Request):
    """Panel de tickets en vivo de la campaña (supervisor de esa campaña o Dirección): quién tiene ticket, desde cuándo, quién pidió apoyo y quién puede tomar el siguiente."""
    _supervisor(request, camp)
    if not tickets.activo(camp):
        return {"activo": False}
    return tickets.panel(camp)


@router.get("/api/auxiliares/{camp}/tickets/ranking")
def tickets_ranking(camp: str, request: Request, periodo: str = "dia"):
    """Ranking del equipo (parche 19.3.0): tickets atendidos y pendientes por agente, del día, la semana o el mes en curso. Supervisor de la campaña o Dirección."""
    _supervisor(request, camp)
    if not tickets.activo(camp):
        return {"activo": False}
    return tickets.ranking(camp, periodo)


@router.get("/api/auxiliares/equipo")
def equipo_del_agente(request: Request, periodo: str = "dia"):
    """Lo mismo para el agente de la campaña, con nombres: la transparencia del equipo. Marca cuál fila es la suya."""
    c = _agente_vigente(request)
    camp = _camp_de(c["num"])
    if not tickets.activo(camp):
        raise HTTPException(status_code=404, detail="Esta función no está activa para tu campaña.")
    r = tickets.ranking(camp, periodo)
    r["yo"] = c["num"]
    return r


@router.get("/api/auxiliares/ticket/historial")
def ticket_historial(ticket: str, request: Request):
    """Historial de movimientos de un ticket (de cualquier agente de la campaña): quién lo tomó, qué datos registró, cómo lo movió y qué comentó."""
    c = _agente_con_tickets(request)
    try:
        return tickets.historial(_camp_de(c["num"]), ticket)
    except store.Conflicto as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/api/auxiliares/tickets/catalogo")
def ticket_catalogo(request: Request):
    """Las subcategorías de la bitácora entre las que el agente elige el tipo de su ticket."""
    _agente_con_tickets(request)
    return {"catalogo": tickets.catalogo()}


@router.get("/api/auxiliares/{camp}/tickets/concentrado.csv")
def tickets_concentrado(camp: str, request: Request, desde: Optional[str] = None, hasta: Optional[str] = None):
    """Concentrado descargable de los tickets que declararon los agentes (con su subcategoría y su estatus). Por omisión, los últimos 31 días."""
    _supervisor(request, camp)
    if not tickets.activo(camp):
        raise HTTPException(404, "Los tickets todavía no están habilitados en esta campaña.")
    h = store.hoy()
    try:
        fin = dt.date.fromisoformat(hasta) if hasta else dt.date.fromisoformat(h)
        ini = dt.date.fromisoformat(desde) if desde else fin - dt.timedelta(days=31)
    except ValueError:
        raise HTTPException(422, "Las fechas van como AAAA-MM-DD.")
    if ini > fin:
        raise HTTPException(422, "La fecha de inicio es posterior a la final.")
    filas = tickets.concentrado(camp, ini.isoformat(), fin.isoformat())
    buf = io.StringIO()
    csv.writer(buf).writerows(filas)
    nombre = f"tickets_{camp}_{ini.isoformat()}_{fin.isoformat()}.csv"
    return Response(content="\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


def _sin_factura_abierta(num: str) -> None:
    """Mientras trabaja una factura (estado «Trabajando») no puede cerrar su jornada: primero termina la interacción."""
    if store.dia_de(num, store.hoy())["estado"] == "fac":
        raise HTTPException(status_code=409, detail="Estás trabajando una factura: termina la interacción (tipifícala y guarda) antes de finalizar tu jornada.")


@router.post("/api/auxiliares/salir")
def salir(request: Request):
    c = g._agente(request)
    _sin_factura_abierta(c["num"])
    r = _registro_hoy(c["num"]) if _evidencia_inicio() else None
    if r and not _cerrado(r):
        raise HTTPException(status_code=409, detail="Para terminar tu jornada usa «Finalizar jornada»: te pedimos foto y ubicación.")
    _acc(store.salir, c["num"])
    return _yo(c)


class EvidenciaIn(EvidenciaOpc):
    pass


@router.post("/api/auxiliares/finalizar")
def finalizar(body: EvidenciaIn, request: Request):
    """Finaliza la jornada Home con foto y ubicación (el mismo registro de las guardias). Con una verificación pendiente primero hay que responderla."""
    c = g._agente(request)
    now = store.ahora()
    d = store.dia_de(c["num"], store.hoy(now), now)
    if d["estado"] == "fac":
        raise HTTPException(status_code=409, detail="Estás trabajando una factura: termina la interacción (tipifícala y guarda) antes de finalizar tu jornada.")
    if not d["mod"]:
        raise HTTPException(status_code=409, detail="No tienes una jornada abierta.")
    if d["mod"] == "ofi":
        raise HTTPException(status_code=409, detail="En Site tu salida es tu checada en el biométrico: aquí no se registra.")
    r = _registro_hoy(c["num"]) if _evidencia_inicio(now) else None
    if r is None:                                                             # jornada abierta antes de que existiera la evidencia: se cierra como siempre
        _acc(store.salir, c["num"])
        return _yo(c)
    if _cerrado(r):
        raise HTTPException(status_code=409, detail="Tu jornada de hoy ya está finalizada.")
    f, mime, la, lo, pr = _evid(body, "finalizar tu jornada")
    try:
        gstore.registrar_salida(c["num"], f, mime, la, lo, pr, None, request.headers.get("user-agent", ""))
    except gstore.Conflicto as e:
        raise HTTPException(status_code=409, detail=str(e))
    cstore.touch(_camp_de(c["num"]))
    try:
        store.salir(c["num"])
    except store.Conflicto:
        pass                                                                  # el tramo ya se había cortado por falta de latido: la salida con evidencia es la que cuenta
    log.info("auxiliares: %s finalizó su jornada Home con evidencia", c["num"])
    return _yo(c)


@router.post("/api/auxiliares/reto")
def reto(body: EvidenciaIn, request: Request):
    """Respuesta a una verificación aleatoria de presencia durante la jornada Home (foto y ubicación)."""
    c = g._agente(request)
    f, mime, la, lo, pr = _evid(body, "confirmar tu presencia")
    try:
        retos.responder(c["num"], f, mime, la, lo, pr, request.headers.get("user-agent", ""))
    except gstore.Conflicto as e:
        raise HTTPException(status_code=409, detail=str(e))
    try:
        store.latido(c["num"])
    except Exception:                                                         # noqa: BLE001
        pass
    return _yo(c)


@router.post("/api/auxiliares/latido")
def latido(request: Request):
    c = g._agente(request)
    abierta = store.latido(c["num"])
    if abierta and _evidencia_inicio():
        try:
            gstore.latido(c["num"])                                           # mantiene viva la jornada de evidencia (de eso depende «en turno» y las verificaciones)
        except Exception:                                                     # noqa: BLE001
            log.exception("auxiliares: latido de evidencia de %s", c["num"])
    return {"abierta": abierta}


# ---------------------------------------------------------------- supervisor
def _agente_dict(num: str, nombre: str, tu: str, d: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {"num": num, "n": nombre, "tu": tu, "mod": (d or {}).get("mod"), "segs": (d or {}).get("segs") or [],
            "nota": next((x["nota"] for x in reversed((d or {}).get("segs") or []) if x.get("nota")), None)}


def _roster_con(dia: Dict[str, Dict[str, Any]], camp: Optional[str] = None) -> list:
    pl = roster.plantilla(camp)
    out = []
    for num, p in pl.items():
        out.append(_agente_dict(num, p["nombre"], p["tu"], dia.get(num)))
    for num, d in dia.items():                              # quien registró pero ya no está en la hoja (o sin horario): también cuenta
        if num not in pl:
            out.append(_agente_dict(num, d["nombre"], roster.TURNO_POR_OMISION, d))
    out.sort(key=lambda a: a["n"].lower())
    return out


@router.get("/api/auxiliares/{camp}/hoy")
def hoy(camp: str, request: Request):
    _supervisor(request, camp)
    now = store.ahora()
    h = store.hoy(now)
    dia = store.dias(camp, h, h, now).get(h, {})
    return {"activo": True, "hoy": h, "ahora": round(store.minutos(now), 2), "desde": DESDE, "agentes": _roster_con(dia, camp)}


def _hm_min(m: Any) -> Optional[str]:
    return None if m is None else f"{int(m) // 60:02d}:{int(m) % 60:02d}"


@router.get("/api/auxiliares/en-vivo")
def en_vivo(request: Request):
    """En vivo (parche 18.27, solo Dirección): los agentes de TODAS las campañas con su Auxiliares de hoy. Por agente: campaña, nombre, No. de empleado, turno,
    modalidad, estado ahora (en línea, comida, personal…, o sin conexión / sin iniciar), desde qué hora, su primera entrada del día, su checada del biométrico y los
    minutos que lleva en comida y en otros auxiliares."""
    s = request.session
    if "correo" not in s:
        raise HTTPException(401, "Sin sesión iniciada.")
    if s.get("perfil") != Perfil.DIRECCION.value:
        raise HTTPException(403, "Solo Dirección ve el En vivo de todas las campañas.")
    from app.notify import asistencia as nasis
    now = store.ahora()
    h = store.hoy(now)
    ahora = store.minutos(now)
    agentes_out = []
    for camp in campanas_store.slugs_con_auxiliares():
        dia = store.dias(camp, h, h, now).get(h, {})
        for a in _roster_con(dia, camp):
            segs = a["segs"]
            abierto = segs[-1] if segs and segs[-1]["b"] is None else None
            estado = abierto["s"] if abierto else ("off" if segs else None)
            def _mins(f):
                return round(sum(((g["b"] if g["b"] is not None else ahora) - g["a"]) for g in segs if f(g)))
            chk = store.checada(a["num"], h)
            agentes_out.append({
                "campana": camp, "campana_nombre": nasis._camp_nombre(camp), "num": a["num"], "n": a["n"], "tu": a["tu"], "mod": a["mod"],
                "estado": estado, "estado_texto": store.NOMBRES.get(estado) if estado else None, "desde": _hm_min(abierto["a"]) if abierto else None,
                "entrada": _hm_min(segs[0]["a"]) if segs else None, "checada": _hm_min(chk), "nota": a["nota"],
                "min_comida": _mins(lambda g: g["s"] in ("com", "des")), "min_otros": _mins(lambda g: g["s"] not in ("on", "com", "des", "fac"))})
    n = {"en_linea": 0, "comida": 0, "otro": 0, "sin_conexion": 0, "sin_iniciar": 0}
    for a in agentes_out:
        e = a["estado"]
        n["en_linea" if e in ("on", "fac") else "comida" if e in ("com", "des") else "otro" if e not in (None, "off") else "sin_conexion" if e == "off" else "sin_iniciar"] += 1
    return {"activo": True, "hoy": h, "ahora": _hm_min(ahora), "resumen": n, "total": len(agentes_out), "agentes": agentes_out}


def _fecha(v: str) -> str:
    try:
        return dt.date.fromisoformat(v).isoformat()
    except ValueError:
        raise HTTPException(422, "Fecha inválida (AAAA-MM-DD).")


@router.get("/api/auxiliares/{camp}/dia")
def dia(camp: str, fecha: str, request: Request):
    _supervisor(request, camp)
    f = _fecha(fecha)
    now = store.ahora()
    if f > store.hoy(now):
        raise HTTPException(422, "Ese día todavía no llega.")
    return {"activo": True, "fecha": f, "agentes": _roster_con(store.dias(camp, f, f, now).get(f, {}), camp)}


@router.get("/api/auxiliares/{camp}/mes")
def mes(camp: str, mes: str, request: Request):
    _supervisor(request, camp)
    try:
        y, m = (int(x) for x in mes.split("-"))
        ini = dt.date(y, m, 1)
    except ValueError:
        raise HTTPException(422, "Mes inválido (AAAA-MM).")
    fin = (dt.date(y + (m == 12), (m % 12) + 1, 1) - dt.timedelta(days=1)).isoformat()
    now = store.ahora()
    fin = min(fin, store.hoy(now))
    por = store.dias(camp, ini.isoformat(), fin, now) if fin >= ini.isoformat() else {}
    pl = roster.plantilla(camp)
    out: Dict[str, Dict[str, Any]] = {}
    for f, d in por.items():
        out[f] = {num: {"mod": x["mod"], "segs": x["segs"], "n": x["nombre"]} for num, x in d.items()}
    return {"activo": True, "mes": mes, "dias": out, "plantilla": [{"num": n, "n": p["nombre"], "tu": p["tu"]} for n, p in pl.items()]}
