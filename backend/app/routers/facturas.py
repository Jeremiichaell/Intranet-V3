"""Trazabilidad de facturas (Mesa de Facturación / Mesa de control, prototipo 18.30).

Supervisor y Dirección (por campaña):
    GET  /api/facturas/{slug}/estado          activo, catálogo, asignación por zona, resumen, últimos lotes
    POST /api/facturas/{slug}/config          activa el módulo y/o reparte las zonas entre los ejecutivos   (solo quien crea campañas)
    POST /api/facturas/{slug}/lote            carga el lote del día (CSV o Excel de EDX); lo nuevo nace «Sin acción»
    GET  /api/facturas/{slug}/buscar          historial completo de una factura (solo lectura)
    GET  /api/facturas/{slug}/pendientes      pendientes con su tiempo corrido (?mes=AAAA-MM&zona=&ag=)
    GET  /api/facturas/{slug}/plantilla.xlsx  plantilla de carga con las columnas del tracker (?zona=) o la de Intercos / Complementos (?proceso=)
    GET  /api/facturas/{slug}/bitacora.xlsx   bitácora en formato Concentrado + tiempo por fase (sin zona ni ejecutivo y con varias zonas: un .zip con un Excel por zona) (?zona=&ag=)
Ejecutivo (agente):
    GET  /api/mis-facturas/estado             si su campaña usa el módulo: catálogo, su zona y sus pendientes
    GET  /api/mis-facturas/buscar?doc=        historial de una factura y cuánto lleva en su última fase
    POST /api/mis-facturas/nueva              marca como nueva una factura que no venía en ningún lote (queda en la bitácora)
    POST /api/mis-facturas/mov                guarda una tipificación (estatus, comentarios obligatorios y tipo de contacto); termina la interacción y vuelve a «En línea»
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.campanas import store
from app.config import config as cfg_app
from app.auxiliares import store as astore
from app.facturas import motor
from app.routers import auxiliares as aux
from app.routers.campanas import _sesion

router = APIRouter(tags=["facturas"])


def _ahora() -> dt.datetime:
    return dt.datetime.now(ZoneInfo(cfg_app.timezone)).replace(tzinfo=None, microsecond=0)


def _camp(slug: str) -> Dict[str, Any]:
    d = store.definidas().get(slug)
    if not d:
        raise HTTPException(404, "Esa campaña no existe o no usa este módulo.")
    return d


def _completo(p: Dict[str, Any]) -> str:
    """Nombre completo, nombre primero («Mario Pérez Díaz»); si el registro no trae las partes, el nombre visible."""
    partes = [str(p.get(k) or "").strip() for k in ("nom", "pat", "mat")]
    return " ".join(x for x in partes if x) or str(p.get("dn") or "").strip()


def _equipo(slug: str) -> Dict[str, str]:
    return {str(p.get("emp") or ""): _completo(p) for p in store.agentes_de(slug) if p.get("emp")}


def _equipo_quien(slug: str) -> Dict[str, str]:
    """Quienes pueden ser «Quién lo trabajó» en Intercos y Complementos: los ejecutivos y también Janet (supervisora), con nombre completo."""
    return {str(p.get("emp") or ""): _completo(p) for p in store.personal(slug) if p.get("emp") and p.get("rol") in ("agente", "supervisor")}


def _activa(slug: str) -> Dict[str, Any]:
    c = _camp(slug)
    if not motor.activo(slug, c.get("nombre", "")):
        raise HTTPException(404, "Esta campaña no usa trazabilidad de facturas.")
    return c


# ---------------------------------------------------------------- supervisor
@router.get("/api/facturas/{slug}/estado")
def estado_sup(slug: str, request: Request):
    _sesion(request)
    c = _camp(slug)
    on = motor.activo(slug, c.get("nombre", ""))
    out: Dict[str, Any] = {"slug": slug, "nombre": c.get("nombre", ""), "activo": on, "catalogo": motor.catalogo(), "medios": motor.MEDIOS,
                           "equipo": [{"emp": e, "nombre": n} for e, n in sorted(_equipo(slug).items(), key=lambda kv: kv[1])], "config": motor.config(slug)}
    if on:
        out["resumen"] = motor.resumen(slug, _ahora())
    return out


class ConfigIn(BaseModel):
    activo: Optional[bool] = None
    asignacion: Optional[Dict[str, List[str]]] = None


@router.post("/api/facturas/{slug}/config")
def config_sup(slug: str, body: ConfigIn, request: Request):
    s = _sesion(request)
    if not store.puede_crear(s.get("correo")):
        raise HTTPException(403, "Solo Jeremy o Ramsés configuran la trazabilidad de facturas.")
    _camp(slug)
    equipo = _equipo(slug)
    if body.asignacion:
        for z, emps in body.asignacion.items():
            for e in emps:
                if e not in equipo:
                    raise HTTPException(422, f"El número {e} no es un ejecutivo de esta campaña.")
    return {"ok": True, "config": motor.fijar_config(slug, body.activo, body.asignacion)}


@router.post("/api/facturas/{slug}/lote")
async def lote(slug: str, request: Request, archivo: UploadFile = File(...), zona: str = Form(""), fecha: str = Form(""), modo: str = Form("diaria"), proceso: str = Form("")):
    s = _sesion(request)
    modo = "tracker" if modo == "tracker" else "diaria"
    proceso = motor.proceso_valido(proceso)
    _activa(slug)
    hoy = _ahora().date()
    try:
        f_lote = dt.date.fromisoformat(fecha) if fecha else hoy
    except ValueError:
        raise HTTPException(422, "La fecha del lote no es válida.")
    if f_lote > hoy:
        raise HTTPException(422, "La fecha del lote no puede ser futura.")
    if (hoy - f_lote).days > 400:                                                                   # facturas de meses atrás que siguen pendientes sí se pueden cargar
        raise HTTPException(422, "La fecha del lote es demasiado antigua (máximo 400 días).")
    contenido = await archivo.read()
    if len(contenido) > 15_000_000:
        raise HTTPException(413, "El archivo es demasiado pesado.")
    try:
        filas, avisos = motor.leer_lote(contenido, archivo.filename or "", proceso)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception:                                                                              # noqa: BLE001
        raise HTTPException(422, "No pude leer el archivo. Guárdalo como Excel (.xlsx) o CSV.")
    if not filas:
        raise HTTPException(422, "El archivo no trae facturas.")
    r = motor.cargar_lote(slug, filas, archivo.filename or "lote", str(s.get("correo", "")).lower(), zona, _ahora(), f_lote.isoformat(), _equipo_quien(slug) if proceso != "Facturas" else _equipo(slug), modo, proceso)
    r["avisos"] = avisos
    if r["sin_zona"]:
        r["avisos"].append(f"{r['sin_zona']} facturas quedaron sin zona: el archivo no trae columna Zona y no elegiste una. No se reparten a ningún ejecutivo.")
    return r


@router.get("/api/facturas/{slug}/pendientes")
def pendientes_sup(slug: str, request: Request, zona: str = "", ag: str = ""):
    _sesion(request)
    _activa(slug)
    return {"pendientes": motor.pendientes(slug, _ahora(), [zona.upper()] if zona else None, ag, todas=not ag)[:500], "nombres": _equipo_quien(slug)}


@router.get("/api/facturas/{slug}/buscar")
def buscar_sup(slug: str, request: Request, doc: str = ""):
    """El supervisor consulta cualquier factura y su historial completo (solo lectura: no cambia ningún estado)."""
    _sesion(request)
    _activa(slug)
    if not doc.strip():
        raise HTTPException(422, "Escribe o pega la factura.")
    r = motor.estado(slug, doc, _ahora())
    return {"encontrada": bool(r), "factura": r, "nombres": _equipo_quien(slug)}


@router.get("/api/facturas/{slug}/plantilla.xlsx")
def plantilla(slug: str, request: Request, zona: str = "", proceso: str = ""):
    _sesion(request)
    _activa(slug)
    b, nombre = motor.plantilla_xlsx(re.sub(r"[^A-Za-z0-9_-]", "", zona)[:12], list(_equipo_quien(slug).values()), proceso)
    return Response(b, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


@router.get("/api/facturas/{slug}/bitacora.xlsx")
def bitacora_sup(slug: str, request: Request, zona: str = "", ag: str = "", mes: str = ""):
    _sesion(request)
    c = _activa(slug)
    if mes and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", mes):
        raise HTTPException(422, "El mes debe ser AAAA-MM.")
    if not zona and not ag and len(motor.zonas_con_facturas(slug)) > 1:                       # «todas» = un Excel por zona, en un .zip
        b, nombre = motor.bitacoras_zip(slug, c.get("nombre", slug), _ahora(), _equipo(slug), mes)
        return Response(b, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{nombre}"'})
    b, nombre = motor.bitacora_xlsx(slug, c.get("nombre", slug), _ahora(), [zona.upper()] if zona else None, ag, _equipo(slug), mes)
    return Response(b, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


# ---------------------------------------------------------------- ejecutivo
def _yo(request: Request):
    c = aux._agente_vigente(request)
    slug = aux._camp_de(c["num"])
    d = store.definidas().get(slug)
    if not d or not motor.activo(slug, d.get("nombre", "")):
        raise HTTPException(404, "Tu campaña no usa trazabilidad de facturas.")
    return c, slug, d


@router.get("/api/mis-facturas/estado")
def estado_ag(request: Request):
    c, slug, d = _yo(request)
    zonas = motor.zonas_de(slug, c["num"])
    ahora = astore.ahora()
    est, doc = astore.dia_de(c["num"], astore.hoy(ahora), ahora)["estado"], motor.trabajo_de(slug, c["num"])
    if est == "fac" and not doc:                                                               # «Trabajando» sin factura abierta: se corrige solo
        _en_linea(c["num"])
    elif est != "fac" and doc:                                                                 # la factura quedó abierta pero ya no está «Trabajando» (se cortó la señal)
        motor.cerrar_trabajo(slug, c["num"])
        doc = None
    return {"activa": True, "trabajando": doc, "slug": slug, "campana": d.get("nombre", ""), "catalogo": motor.catalogo(para_elegir=True), "medios": motor.MEDIOS, "zonas": zonas,
            "pendientes": (motor.pendientes(slug, _ahora()) if motor.es_mesa_ir(d.get("nombre", "")) else motor.pendientes(slug, _ahora(), zonas or None, c["num"] if not zonas else ""))[:300]}      # solo IR Mesa de Control: todos ven las pendientes de todos (19.0.7)


def _trabajando(num: str) -> None:
    """Al buscar una factura el ejecutivo pasa de «En línea» a «Trabajando»: ese es el tiempo real que dedica a las facturas."""
    ahora = astore.ahora()
    est = astore.dia_de(num, astore.hoy(ahora), ahora)["estado"]
    if est == "on":
        astore.cambiar(num, "fac", None, ahora)
    elif est != "fac":
        raise HTTPException(409, "Para trabajar una factura debes estar «En línea». Termina tu auxiliar y vuelve a intentar.")


def _en_linea(num: str) -> None:
    ahora = astore.ahora()
    if astore.dia_de(num, astore.hoy(ahora), ahora)["estado"] == "fac":
        astore.cambiar(num, "on", None, ahora)


class BuscarIn(BaseModel):
    doc: str = Field(default="", max_length=80)


@router.post("/api/mis-facturas/buscar")
def buscar_ag(body: BuscarIn, request: Request):
    c, slug, d = _yo(request)
    if not body.doc.strip():
        raise HTTPException(422, "Escribe o pega la factura.")
    _trabajando(c["num"])
    motor.abrir_trabajo(slug, c["num"], body.doc, _ahora(), c.get("nombre", ""))
    r = motor.estado(slug, body.doc, _ahora())
    return {"encontrada": bool(r), "factura": r}


class MovIn(BaseModel):
    doc: str = Field(min_length=1, max_length=80)
    est: str
    comentarios: str = ""
    medio: str = ""


@router.post("/api/mis-facturas/mov")
def mov_ag(body: MovIn, request: Request):
    c, slug, d = _yo(request)
    zonas = motor.zonas_de(slug, c["num"])
    try:
        r = motor.registrar(slug, body.doc, body.est, c["num"], c.get("nombre", ""), _ahora(), body.comentarios, body.medio)
    except ValueError as e:
        raise HTTPException(422, str(e))
    motor.cerrar_trabajo(slug, c["num"])
    _en_linea(c["num"])                                                                        # guardar finaliza la interacción: de «Trabajando» a «En línea»
    return {"ok": True, "factura": r}


@router.post("/api/mis-facturas/regresar")
def regresar_ag(request: Request):
    """Solo estaba consultando: vuelve a «En línea» sin tipificar y ese tiempo se guarda como consulta (parche 19.0.8)."""
    c, slug, d = _yo(request)
    r = motor.regresar_trabajo(slug, c["num"], c.get("nombre", ""), _ahora())
    _en_linea(c["num"])
    return {"ok": True, "consulta": r}


class NuevaIn(BaseModel):
    doc: str = Field(min_length=1, max_length=80)


@router.post("/api/mis-facturas/nueva")
def nueva_ag(body: NuevaIn, request: Request):
    c, slug, d = _yo(request)
    zonas = motor.zonas_de(slug, c["num"])
    _trabajando(c["num"])
    motor.abrir_trabajo(slug, c["num"], body.doc, _ahora(), c.get("nombre", ""))
    try:
        r = motor.crear_nueva(slug, body.doc, c["num"], c.get("nombre", ""), zonas[0] if zonas else "", _ahora())
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True, "factura": r}
