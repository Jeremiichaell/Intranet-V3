"""Modo operativo de supervisores (parche 19.1).

    GET    /operativo                       pantalla (la del agente, sin auxiliares: solo «Conectado» y «Registrar actividad»)
    GET    /api/operativo/estado            conexión de hoy y actividades del día
    POST   /api/operativo/conectar          abre la conexión de hoy (hora del servidor)
    POST   /api/operativo/salir             cierra la conexión
    POST   /api/operativo/actividad         registra una actividad: tipo, referencia opcional, inicio, fin y comentario obligatorio
    DELETE /api/operativo/actividad/{id}    quita una actividad del día
Dirección (programa el home de los supervisores y ve el cumplimiento):
    GET    /api/operativo/equipo?fecha=     supervisores con su home programado, lo que se conectaron, el resultado y sus actividades
    POST   /api/operativo/programar         programa home (todo el día o en horas) para uno o varios supervisores en un rango de fechas
    DELETE /api/operativo/programar         quita el home programado de un supervisor en una fecha

Solo para Supervisor y Dirección con sesión iniciada; cada quien ve y registra únicamente lo suyo.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from app.access.profiles import Perfil, directory
from app.guardias import evidencia
from app.operativo import facturas as fac, store

router = APIRouter(tags=["operativo"])
_HORA = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _yo(request: Request) -> Dict[str, Any]:
    s = request.session
    if "correo" not in s:
        raise HTTPException(401, "Sin sesión iniciada.")
    if s.get("perfil") not in (Perfil.SUPERVISOR.value, Perfil.DIRECCION.value):
        raise HTTPException(403, "El modo operativo es para supervisores.")
    return s


def _exige(s: Dict[str, Any]) -> bool:
    """La regla aplica a los supervisores; Dirección (quien programa) entra siempre."""
    return store.regla_activa() and s.get("perfil") == Perfil.SUPERVISOR.value


def _solo_conexion(s: Dict[str, Any]) -> bool:
    """Dirección (Jeremy, Ramsés, Luis, Arturo, Alan) solo marca su conexión: se guarda la hora de entrada y de salida, sin actividades, foto ni ubicación."""
    return s.get("perfil") == Perfil.DIRECCION.value


def _fac_estado(s: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Supervisora de una campaña con facturas (Janet): su parte operativa funciona como la de un ejecutivo IR."""
    ctx = fac.contexto(s)
    return fac.estado(ctx, store.ahora_local()) if ctx else None


def _fac_ctx(s: Dict[str, Any]) -> Dict[str, Any]:
    ctx = fac.contexto(s)
    if not ctx:
        raise HTTPException(404, "Tu campaña no usa trazabilidad de facturas.")
    return ctx


def _puede_conectar(s: Dict[str, Any], fecha: str) -> bool:
    """Se conecta quien tiene home programado o quien ya checó en el biométrico (en sitio); Dirección siempre (parche 19.0.7)."""
    if not _exige(s) or store.prog_de(s["correo"], fecha):
        return True
    from app.routers.checadas import biometrico_del_dia
    return bool(biometrico_del_dia(s["correo"], fecha))


def _estado(s: Dict[str, Any]) -> Dict[str, Any]:
    t = store.ahora_local()
    fecha, hora = t.date().isoformat(), store.hhmm(t)
    d = store.dia(s["correo"], fecha)
    abierta = bool(d["ses"]) and d["ses"][-1].get("b") is None
    acts = sorted(d["acts"], key=lambda a: a["ini"])
    return {"nombre": s.get("nombre") or s["correo"], "correo": s["correo"], "fecha": fecha, "hora": hora, "conectado": abierta,
            "desde": d["ses"][-1]["a"] if abierta else None, "sesiones": d["ses"], "actividades": acts, "tipos": store.TIPOS, "sugerencias": store.SUGERENCIAS_ADMIN,
            "min_conectado": store.minutos_en(d["ses"], hora), "min_actividades": sum(max(0, store.a_min(a["fin"]) - store.a_min(a["ini"])) for a in acts),
            "programado": store.prog_de(s["correo"], fecha), "regla": _exige(s), "evidencia": _pide_evidencia(s, fecha), "biometrico": store.evidencia_activa() and not _solo_conexion(s) and not _pide_evidencia(s, fecha), "puede_conectar": _puede_conectar(s, fecha), "proximos": store.prog_proximos(s["correo"], fecha), "es_direccion": s.get("perfil") == Perfil.DIRECCION.value, "registra_actividades": not _solo_conexion(s), "facturas": _fac_estado(s),
            "resultado": store.resultado(store.prog_de(s["correo"], fecha), d["ses"], fecha, fecha, hora)}


@router.get("/operativo", response_class=HTMLResponse)
def pantalla(request: Request):
    if request.session.get("perfil") not in (Perfil.SUPERVISOR.value, Perfil.DIRECCION.value):
        return RedirectResponse("/")
    with open(os.path.join(_DIR, "frontend", "operativo.html"), encoding="utf-8") as f:
        html = f.read()
    with open(os.path.join(_DIR, "frontend", "auxiliares.html"), encoding="utf-8") as f:       # mismo diseño que la pantalla del agente
        aux = f.read()
    css = re.search(r"<style>(.*?)</style>", aux, re.S)
    fx = re.search(r'<style id="fx-css">(.*?)</style>', aux, re.S)                  # el mismo diseño del panel de facturas del ejecutivo
    return HTMLResponse(html.replace("/*__AUX_CSS__*/", css.group(1) if css else "").replace("/*__FX_CSS__*/", fx.group(1) if fx else ""), headers={"Cache-Control": "no-store"})


@router.get("/api/operativo/estado")
def estado(request: Request):
    return _estado(_yo(request))


class Evidencia(BaseModel):
    foto: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    precision: Optional[float] = None


def _pide_evidencia(s: Dict[str, Any], fecha: str) -> bool:
    """Foto y ubicación solo si es home de verdad: si ya pasó por el checador biométrico ese día, se conecta y sale sin foto."""
    if not store.evidencia_activa() or _solo_conexion(s):
        return False
    from app.routers.checadas import biometrico_del_dia
    return not biometrico_del_dia(s["correo"], fecha)


def _ev(body: Optional[Evidencia], s: Dict[str, Any], fecha: str, hora: str, cual: str, para: str) -> Optional[Dict[str, Any]]:
    """Foto y ubicación validadas y guardadas; None si la regla está apagada. Si faltan o no sirven: 400 con un mensaje para la persona."""
    if not _pide_evidencia(s, fecha):
        return None
    if body is None or not body.foto or body.lat is None or body.lon is None:
        raise HTTPException(400, "Para %s toma tu foto y comparte tu ubicación." % para)
    try:
        raw, _mime = evidencia.foto(body.foto)
        la, lo, pr = evidencia.ubicacion(body.lat, body.lon, body.precision)
    except evidencia.EvidenciaError as e:
        raise HTTPException(400, str(e))
    return {"lat": la, "lon": lo, "pr": pr, "foto": store.guardar_foto(s["correo"], fecha, hora, cual, raw)}


@router.post("/api/operativo/conectar")
def conectar(request: Request, body: Optional[Evidencia] = None):
    s = _yo(request)
    t = store.ahora_local()
    fecha, hora = t.date().isoformat(), store.hhmm(t)
    if not _puede_conectar(s, fecha):
        raise HTTPException(403, "No tienes home programado hoy ni checada en el biométrico. Pídele a Dirección que programe tu home o checa en sitio para poder conectarte.")
    d = store.dia(s["correo"], fecha)
    if d["ses"] and d["ses"][-1].get("b") is None:
        return _estado(s)                                           # ya estaba conectado
    store.conectar(s["correo"], fecha, hora, _ev(body, s, fecha, hora, "e", "conectarte"))
    return _estado(s)


@router.post("/api/operativo/salir")
def salir(request: Request, body: Optional[Evidencia] = None):
    s = _yo(request)
    t = store.ahora_local()
    fecha, hora = t.date().isoformat(), store.hhmm(t)
    d = store.dia(s["correo"], fecha)
    if d["ses"] and d["ses"][-1].get("b") is None:
        store.salir(s["correo"], fecha, hora, _ev(body, s, fecha, hora, "s", "registrar tu salida"))
    return _estado(s)


@router.get("/api/operativo/foto")
def foto(request: Request, ruta: str):
    """La foto de una conexión o salida (solo Dirección, para revisar el cumplimiento)."""
    _direccion(request)
    raw = store.leer_foto(ruta)
    if raw is None:
        raise HTTPException(404, "No encontré esa foto.")
    return Response(raw, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


class Actividad(BaseModel):
    tipo: str = Field(..., max_length=40)
    ref: str = Field("", max_length=400)             # operativa: números de factura o folio, separados por coma o espacio
    desc: str = Field("", max_length=80)             # administrativa: qué actividad fue
    ini: str
    fin: str
    comentario: str = Field("", max_length=500)


@router.post("/api/operativo/actividad")
def registrar(body: Actividad, request: Request):
    s = _yo(request)
    if _solo_conexion(s):
        raise HTTPException(403, "Dirección solo marca su conexión: no registra actividades.")
    if body.tipo not in store.TIPOS:
        raise HTTPException(422, "Elige un tipo de actividad.")
    if body.tipo == "Operativa" and fac.contexto(s):
        raise HTTPException(422, "Tu parte operativa se registra buscando la factura y tipificándola: el tiempo se calcula solo.")
    if not (_HORA.match(body.ini) and _HORA.match(body.fin)):
        raise HTTPException(422, "Escribe la hora de inicio y la de fin.")
    if store.a_min(body.fin) <= store.a_min(body.ini):
        raise HTTPException(422, "La hora de fin debe ser después de la de inicio.")
    ref, desc = "", ""
    if body.tipo == "Operativa":
        vistos, nums = set(), []
        for x in re.split(r"[,;\s]+", body.ref.strip()):
            if x and x.upper() not in vistos:
                vistos.add(x.upper())
                nums.append(x)
        if not nums:
            raise HTTPException(422, "Escribe el número de factura o de folio.")
        if len(nums) > 20 or any(len(x) > 30 for x in nums):
            raise HTTPException(422, "Revisa los números: hasta 20, de máximo 30 caracteres cada uno.")
        ref = ", ".join(nums)                         # cada número una sola vez
    else:
        desc = re.sub(r"\s+", " ", body.desc).strip()
        if not desc:
            raise HTTPException(422, "Escribe qué actividad realizaste (por ejemplo: presentación, reporte, gestión de equipo).")
    com = body.comentario.strip()
    if not com:
        raise HTTPException(422, "El comentario es obligatorio: cuenta brevemente qué hiciste.")
    t = store.ahora_local()
    if store.a_min(body.ini) > store.a_min(store.hhmm(t)):
        raise HTTPException(422, "La actividad no puede empezar en el futuro.")
    store.actividad(s["correo"], t.date().isoformat(), body.tipo, ref, desc, body.ini, body.fin, com, store.hhmm(t))
    return _estado(s)


class FacBuscar(BaseModel):
    doc: str = Field(default="", max_length=80)


class FacMov(BaseModel):
    doc: str = Field(min_length=1, max_length=80)
    est: str
    comentarios: str = ""
    medio: str = ""


@router.post("/api/operativo/facturas/buscar")
def fac_buscar(body: FacBuscar, request: Request):
    s = _yo(request)
    ctx = _fac_ctx(s)
    if not body.doc.strip():
        raise HTTPException(422, "Escribe o pega la factura.")
    return fac.buscar(ctx, body.doc, store.ahora_local())


@router.post("/api/operativo/facturas/nueva")
def fac_nueva(body: FacBuscar, request: Request):
    s = _yo(request)
    ctx = _fac_ctx(s)
    if not body.doc.strip():
        raise HTTPException(422, "Escribe la factura.")
    try:
        return fac.nueva(ctx, body.doc, store.ahora_local())
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/api/operativo/facturas/mov")
def fac_mov(body: FacMov, request: Request):
    s = _yo(request)
    ctx = _fac_ctx(s)
    try:
        r = fac.guardar(ctx, s["correo"], body.doc, body.est, body.comentarios, body.medio, store.ahora_local())
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"ok": True, "factura": r, "estado": _estado(s)}


@router.post("/api/operativo/facturas/regresar")
def fac_regresar(request: Request):
    s = _yo(request)
    fac.regresar(_fac_ctx(s), s["correo"], store.ahora_local())
    return _estado(s)


@router.get("/api/operativo/bitacora.xlsx")
def bitacora_xlsx(request: Request):
    s = _yo(request)
    b, nombre = fac.bitacora_xlsx(s["correo"], str(s.get("nombre") or s["correo"]), store.ahora_local())
    return Response(b, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


@router.delete("/api/operativo/actividad/{ident}")
def quitar(ident: str, request: Request):
    s = _yo(request)
    if s.get("perfil") != Perfil.DIRECCION.value:
        raise HTTPException(403, "Una actividad registrada no se puede quitar: pídele a Dirección que la corrija.")
    t = store.ahora_local()
    if not store.borrar(s["correo"], t.date().isoformat(), ident):
        raise HTTPException(404, "No encontré esa actividad.")
    return _estado(s)


# ---------------------------------------------------------------- Dirección: programar home y ver el cumplimiento
def _direccion(request: Request) -> Dict[str, Any]:
    s = _yo(request)
    if s.get("perfil") != Perfil.DIRECCION.value:
        raise HTTPException(403, "Solo Dirección programa el home de los supervisores.")
    return s


def _supervisores() -> List[Dict[str, str]]:
    return sorted(({"correo": a.correo.lower(), "nombre": a.nombre} for a in directory.all_accesses() if a.perfil == Perfil.SUPERVISOR), key=lambda x: x["nombre"])


def _fecha(f: str) -> str:
    try:
        return dt.date.fromisoformat(f).isoformat()
    except (TypeError, ValueError):
        raise HTTPException(422, "Fecha inválida (usa AAAA-MM-DD).")


@router.get("/api/operativo/equipo")
def equipo(request: Request, fecha: str = ""):
    _direccion(request)
    t = store.ahora_local()
    hoy = t.date().isoformat()
    f = _fecha(fecha) if fecha else hoy
    prog = store.prog_dia(f)
    filas = []
    for p in _supervisores():
        d = store.dia(p["correo"], f)
        pr = prog.get(p["correo"])
        filas.append({**p, "programado": pr, "sesiones": d["ses"], "actividades": sorted(d["acts"], key=lambda a: a["ini"]),
                      "resultado": store.resultado(pr, d["ses"], f, hoy, store.hhmm(t))})
    return {"fecha": f, "hoy": hoy, "hora": store.hhmm(t), "supervisores": filas}


class Programa(BaseModel):
    correos: List[str] = Field(..., min_length=1, max_length=100)
    desde: str
    hasta: Optional[str] = None
    tipo: str = "dia"
    ini: str = ""
    fin: str = ""
    modo: str = "presencial"                    # solo para tipo "ext": presencial (checador) o home (dash)


@router.post("/api/operativo/programar")
def programar(body: Programa, request: Request):
    s = _direccion(request)
    t = store.ahora_local()
    a, b = _fecha(body.desde), _fecha(body.hasta or body.desde)
    if b < a:
        raise HTTPException(422, "La fecha final no puede ser anterior a la inicial.")
    atras = (t.date() - dt.timedelta(days=store.MAX_ATRAS_EXT)).isoformat() if body.tipo == "ext" else t.date().isoformat()      # 19.1.1: la jornada extemporánea se puede registrar hasta 14 días atrás
    if a < atras:
        raise HTTPException(422, "Solo se programa de hoy en adelante." if body.tipo != "ext" else "Solo se puede registrar una jornada extemporánea hasta %d días atrás." % store.MAX_ATRAS_EXT)
    n = (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days + 1
    if n > store.MAX_DIAS_RANGO:
        raise HTTPException(422, "Programa hasta %d días a la vez." % store.MAX_DIAS_RANGO)
    if body.tipo not in ("dia", "horas", "ext"):
        raise HTTPException(422, "Elige si es todo el día, por horas o horario extemporáneo.")
    if body.tipo in ("horas", "ext"):
        if not (_HORA.match(body.ini) and _HORA.match(body.fin)):
            raise HTTPException(422, "Escribe la hora de inicio y la de fin.")
        if store.a_min(body.fin) == store.a_min(body.ini) or (body.tipo == "horas" and store.a_min(body.fin) < store.a_min(body.ini)):
            raise HTTPException(422, "Escribe la hora de inicio y una de fin posterior." if body.tipo == "horas" else "La hora de fin debe ser distinta de la de inicio (si termina de madrugada, se toma como el día siguiente).")
    if body.tipo == "ext" and body.modo not in ("presencial", "home"):
        raise HTTPException(422, "Elige si la jornada extemporánea es presencial o home office.")
    validos = {p["correo"] for p in _supervisores()}
    correos = [c.strip().lower() for c in body.correos]
    if any(c not in validos for c in correos):
        raise HTTPException(422, "Alguien de la lista no es supervisor.")
    fechas = [(dt.date.fromisoformat(a) + dt.timedelta(days=i)).isoformat() for i in range(n)]
    cambios = store.programar(correos, fechas, body.tipo, body.ini if body.tipo in ("horas", "ext") else "", body.fin if body.tipo in ("horas", "ext") else "", s.get("nombre") or s["correo"], t.isoformat(timespec="minutes"), body.modo)
    return {"cambios": cambios, "dias": len(fechas), "supervisores": len(correos)}


@router.delete("/api/operativo/programar")
def quitar_programa(request: Request, correo: str, fecha: str):
    _direccion(request)
    if not store.quitar_prog(correo, _fecha(fecha)):
        raise HTTPException(404, "Ese día no tenía home programado.")
    return {"ok": True}


@router.get("/api/operativo/programados")
def programados(request: Request):
    """Home programado de hoy en adelante con nombre (lo usa el panel de Asistencia). Lo ven supervisores y Dirección."""
    _yo(request)
    t = store.ahora_local()
    nombres = {p["correo"]: p["nombre"] for p in _supervisores()}
    dias: Dict[str, List[Dict[str, Any]]] = {}
    for f, v in store.prog_desde(t.date().isoformat()).items():
        dias[f] = sorted(({"nombre": nombres.get(c, c), "correo": c, "tipo": x["tipo"], "ini": x["ini"], "fin": x["fin"]} for c, x in v.items()), key=lambda x: x["nombre"])
    return {"dias": dias, "activo": store.regla_activa(), "hoy": t.date().isoformat()}


@router.get("/api/operativo/supervisores")
def supervisores(request: Request):
    _direccion(request)
    return {"supervisores": _supervisores()}
