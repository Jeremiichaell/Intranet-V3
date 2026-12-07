"""
Campañas desde el dashboard (parche 18.5): crear una campaña con su layout de personal y consultarla.

    GET  /api/campanas                     campañas dadas de alta aquí (sin Conekta) + si quien pregunta puede crear   (Supervisor y Dirección)
    GET  /api/campanas/{slug}/personal     el personal de una campaña con su horario                                    (Supervisor y Dirección)
    GET  /api/campanas/lideres             Personal de «Liderazgo y administración»: líderes de las campañas, de Conekta y altas manuales   (solo Dirección)
    POST /api/campanas/lideres/alta|baja|reactivar   altas manuales (administrativos o líderes sin campaña fija)   (solo Dirección)
    GET  /api/campanas/plantilla.xlsx      plantilla Excel del layout de personal                                       (solo quien crea)
    POST /api/campanas/leer                lee el .xlsx del layout y lo devuelve como filas                             (solo quien crea)
    POST /api/campanas/revisar             valida la campaña y el layout y devuelve la vista previa (no guarda nada)    (solo quien crea)
    POST /api/campanas/confirmar           guarda la campaña y su personal (modo "crear") o suma personal (modo "personal")   (solo quien crea)
    POST /api/campanas/{slug}/deshacer     deshace la campaña completa mientras no tenga movimientos                    (solo quien crea)
    POST /api/campanas/{slug}/baja         da de baja a una persona (fecha, motivo, alcance); se deshace desde el Historial  (solo quien crea)
    POST /api/campanas/{slug}/config       cambia contrato, posiciones, plantilla contratada o inicio de operación       (solo quien crea)

Quién crea: Jeremy y Ramsés (app/campanas/store.py -> creadores(); CAMPANAS_ADMINS lo cambia). Supervisor y Team Leader ven lo mismo.
Sin BITACORA_DB_URL todo contesta 503 {"activo": false}. El servidor revalida SIEMPRE lo que manda el navegador.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import io
import logging
import os
import re
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.access.profiles import Perfil
from app.asistencia import permisos
from app.bitacora import db, validar as bval
from app.campanas import conekta as cnk, edicion, plantilla, store, validar
from app.config import config
from app.guardias import agentes

router = APIRouter(prefix="/api/campanas", tags=["campanas"])

_LOGOS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend", "logos")


@router.get("/{slug}/logo.png")
def logo_campana(slug: str):
    """Mini logo de la campaña (frontend/logos/<slug>.png). Si no existe contesta 404 y el dashboard muestra una inicial con el color de la campaña."""
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", slug):
        raise HTTPException(status_code=404, detail="No existe.")
    f = os.path.join(_LOGOS, slug + ".png")
    if not os.path.isfile(f):
        raise HTTPException(status_code=404, detail="No existe.")
    return FileResponse(f, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})
log = logging.getLogger("campanas.router")

MAX_FILAS = 2000
MAX_XLSX = 8 * 1024 * 1024


def _hoy() -> dt.date:
    return dt.datetime.now(ZoneInfo(config.timezone)).date()


def _sesion(request: Request) -> dict:
    s = request.session
    if "correo" not in s:
        raise HTTPException(401, "Sin sesión iniciada.")
    if s.get("perfil") not in (Perfil.SUPERVISOR.value, Perfil.DIRECCION.value):
        raise HTTPException(403, "Tu perfil no puede ver campañas.")
    if not db.activo():
        raise HTTPException(503, detail={"activo": False, "mensaje": "Las campañas desde el dashboard no están activas en este servidor (falta BITACORA_DB_URL)."})
    return s


def _creador(request: Request) -> dict:
    s = _sesion(request)
    if not store.puede_crear(s.get("correo")):
        raise HTTPException(403, "Solo Jeremy o Ramsés pueden crear campañas y cargar su personal.")
    return s


def _quien(s: dict) -> str:
    return str(s.get("correo", "")).lower()


def _tiene_produccion(slug: str) -> bool:
    try:
        from app.produccion import motor
        return bool(motor.config(slug))
    except Exception:                                                              # noqa: BLE001
        return False


def _tiene_kpis(slug: str) -> bool:
    """KPIs de una campaña nueva: solo existe cuando ya cargó datos y su producción se configuró con SLA (ese cumplimiento es su KPI)."""
    try:
        from app.produccion import motor
        c = motor.config(slug)
        return bool(c and motor.hay_sla(c) and c.get("kpis_activo", True) and motor.tiene_datos(slug))
    except Exception:                                                              # noqa: BLE001
        return False


def _tiene_pendientes(slug: str) -> bool:
    """Pendientes de una campaña nueva: solo aparece cuando ya cargó datos y dijo que le quedan pendientes al día siguiente."""
    try:
        from app.produccion import motor
        c = motor.config(slug)
        return bool(c and c.get("pendientes") and motor.tiene_datos(slug))
    except Exception:                                                              # noqa: BLE001
        return False


def _tiene_facturas(d: Dict[str, Any]) -> bool:
    """Trazabilidad de facturas (Mesa de Facturación): se enciende sola en campañas de facturación o cuando quien crea campañas la activa."""
    try:
        from app.facturas import motor
        return motor.activo(d["slug"], d.get("nombre", ""))
    except Exception:                                                              # noqa: BLE001
        return False


def _publica(d: Dict[str, Any]) -> Dict[str, Any]:
    p = store.personal(d["slug"])
    return {"slug": d["slug"], "nombre": d["nombre"], "cliente": d.get("cliente", ""), "tipo": d.get("tipo", "CC"), "descripcion": d.get("descripcion", ""),
            "inicio": d.get("inicio"), "inicio_operacion": d.get("inicio_operacion") or d.get("inicio"), "plantilla_contratada": d.get("plantilla_contratada"), "lote": d.get("lote"),
            "contrato": d.get("contrato"), "indefinido": bool(d.get("indefinido")), "inicio_contrato": d.get("inicio_contrato"), "fin_contrato": d.get("fin_contrato"),
            "posiciones": d.get("posiciones") or [], "multi": bool(d.get("multi")),
            "kpis": _tiene_kpis(d["slug"]) and not _tiene_facturas(d), "pendientes": _tiene_pendientes(d["slug"]), "produccion": _tiene_produccion(d["slug"]), "facturas": _tiene_facturas(d),
            "agentes": sum(1 for x in p if x["rol"] == "agente"), "team_leaders": sum(1 for x in p if x["rol"] == "team_leader"),
            "supervisores": sum(1 for x in p if x["rol"] == "supervisor")}


def para_pagina(s: dict) -> Dict[str, Any]:
    """Lo que el dashboard necesita al abrir (se inyecta en window.__campanas). Nunca rompe la página."""
    try:
        if s.get("perfil") not in (Perfil.SUPERVISOR.value, Perfil.DIRECCION.value) or not db.activo():
            return {"activo": False, "campanas": [], "puede_crear": False}
        return {"activo": True, "campanas": [_publica(d) for _, d in sorted(store.definidas().items())], "puede_crear": store.puede_crear(s.get("correo")),
                "lider": s.get("perfil") == Perfil.DIRECCION.value,                 # «Liderazgo y administración» completa: solo Dirección
                "lider_vista": s.get("perfil") == Perfil.SUPERVISOR.value}          # el Supervisor ve solo su Asistencia y pide sus vacaciones (parche 19.0.3)
    except Exception:                                                              # noqa: BLE001
        log.exception("campanas: no se pudo armar el estado para la página")
        return {"activo": False, "campanas": [], "puede_crear": False}


@router.get("")
def lista(request: Request):
    s = _sesion(request)
    return para_pagina(s)


@router.get("/plantilla.xlsx")
def descargar_plantilla(request: Request, slug: str = "", nombre: str = "", posiciones: str = "", multi: int = 0):
    """Con slug usa la campaña ya creada; sin slug (asistente «Nueva campaña») toma nombre, posiciones (separadas por coma) y multi del navegador."""
    _creador(request)
    if slug and slug in store.definidas():
        c = store.definidas()[slug]
    else:
        c = {"nombre": nombre.strip()[:60] or "Nueva campaña", "posiciones": validar.posiciones_de(posiciones)[:12], "multi": bool(multi)}
    return Response(plantilla.generar(c), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="Plantilla_Personal_Campana.xlsx"', "Cache-Control": "no-store"})


def _conexion(slug: str, p: Dict[str, Any], cache: Dict[str, Any], cuentas_estado: Dict[str, str]) -> Dict[str, Any]:
    """Qué tan conectada está la persona: ¿ya hay checadas suyas del biométrico? y, si es agente, ¿ya creó su usuario y Dirección lo aprobó?"""
    emp = str(p["emp"])
    bio = bool(((cache.get("days") or {}).get(emp)) or ((cache.get("hoy") or {}).get("p") or {}).get(emp)
               or any(emp in ((v or {}).get("p") or {}) for v in (cache.get("finde") or {}).values()))
    usr = cuentas_estado.get(emp) if p.get("rol") == "agente" else None
    return {"bio": bio, "usr": usr}


def _estado_cuentas() -> Dict[str, str]:
    try:
        from app.guardias import cuentas
        return cuentas.estados()
    except Exception:                                                              # noqa: BLE001
        return {}


def _direccion(request: Request) -> dict:
    s = _sesion(request)
    if s.get("perfil") != Perfil.DIRECCION.value:
        raise HTTPException(403, "Liderazgo y administración solo lo ve y lo maneja Dirección.")
    return s


@router.get("/headcount")
def headcount_lista(request: Request):
    """Headcount (solo Dirección): todo el personal de todas las campañas con su horario y comida. Una fila por persona y campaña."""
    _direccion(request)
    from app.campanas import headcount
    filas = headcount.filas()
    por_rol: Dict[str, int] = {}
    for f in filas:
        por_rol[f["rol"]] = por_rol.get(f["rol"], 0) + 1
    return {"filas": filas, "total": len(filas), "por_rol": por_rol}


@router.get("/lideres")
def lideres(request: Request):
    """«Liderazgo y administración» (solo Dirección): los Team Leaders y Supervisores de las campañas dadas de alta desde el dashboard, los de Conekta y las personas
    dadas de alta a mano (administrativos o líderes que no están fijos en una campaña), una vez por persona, con su horario, correo, las campañas que cubren y si ya hay
    checadas suyas del biométrico. `bajas` trae a quienes se dieron de baja (solo las de alta manual se pueden dar de baja desde aquí).
    Al Supervisor (parche 19.0.3) solo se le entrega lo que necesita la Asistencia: nombre, apellidos, número, horario y cuál es él (`yo`); nada de correos, retros ni conexión."""
    s = _sesion(request)
    if s.get("perfil") == Perfil.SUPERVISOR.value:
        from app.asistencia import permisos as _perm
        yo = _perm.lider_propio(s)
        mini = [{**{k: p.get(k) for k in ("emp", "dn", "cn", "pat", "mat", "nom", "ent", "sal", "hh", "ing", "rol")}, "yo": bool(yo and str(yo.get("emp")) == str(p.get("emp")))}
                for p in store.lideres()]
        return {"lideres": mini, "bajas": [], "campanas": [], "base": store.campana_base()}
    _direccion(request)
    try:
        from app.checadas import store as cstore
        cache = cstore.load_cache(store.LIDER) or {}
    except Exception:                                                              # noqa: BLE001
        cache = {}
    out, bajas = [], []
    for p in store.lideres(con_bajas=True):
        q = dict(p)
        q["conexion"] = _conexion(store.LIDER, {"emp": p["emp"], "rol": "lider"}, cache, {})
        q["retros"] = _retros_de(p)
        (bajas if q.get("baja") else out).append(q)
    return {"lideres": out, "bajas": bajas, "campanas": [{"slug": k, "nombre": v.get("nombre") or k} for k, v in sorted(store.definidas().items())], "base": store.campana_base()}


def _retros_de(p: Dict[str, Any]) -> Dict[str, Any]:
    """¿Puede esta persona de Liderazgo brindar retroalimentaciones? Por campaña que cubre (`campanas`) y en conjunto (`puede` = en alguna). Sin campaña no aplica."""
    nombre, mail = str(p.get("dn") or p.get("cn") or ""), str(p.get("mail") or "")
    por = {c["slug"]: permisos.estado_persona(c["slug"], nombre, mail) for c in (p.get("campanas") or [])}
    expl = [v["explicito"] for v in por.values() if v["explicito"] is not None]
    return {"aplica": bool(por), "puede": any(v["puede"] for v in por.values()), "explicito": (all(expl) if expl else None), "por_campana": por}


class PermisoRetrosIn(BaseModel):
    emp: str
    valor: bool
    campana: str = ""                           # vacío = todas las campañas que cubre la persona
    mail: str = ""                              # su correo de acceso al dash, si todavía no lo tiene capturado (con él se le reconoce sin duda)


@router.post("/permisos/retros")
def permiso_retros(b: PermisoRetrosIn, request: Request):
    """Dirección decide quién puede preparar, guardar y descargar retroalimentaciones y minutas (parche 18.12). Se guarda como un lote «permiso» (Historial, se deshace)."""
    s = _direccion(request)
    p = next((x for x in store.lideres() if str(x["emp"]) == str(b.emp).strip()), None)
    if not p:
        raise HTTPException(404, "Esa persona no es Team Leader ni Supervisor vigente de una campaña.")
    if p.get("rol") not in ("team_leader", "supervisor") and not any(c.get("rol") in ("team_leader", "supervisor") for c in (p.get("campanas") or [])):
        raise HTTPException(409, "Solo los Team Leaders y Supervisores pueden brindar retroalimentaciones.")
    camps = [c["slug"] for c in (p.get("campanas") or [])]
    if not camps:
        raise HTTPException(409, "Esa persona no cubre ninguna campaña: el permiso se da por campaña.")
    if b.campana:
        if b.campana not in camps:
            raise HTTPException(409, "Esa persona no cubre esa campaña.")
        camps = [b.campana]
    mail = (b.mail or p.get("mail") or "").strip().lower()
    if b.mail and not validar._MAIL.match(mail):
        raise HTTPException(409, "Correo: revisa el formato (nombre@dominio.com).")
    nombre = str(p.get("dn") or p.get("cn") or p["emp"])
    lotes = [store.fijar_permiso_retros(c, str(p["emp"]), nombre, mail, b.valor, _quien(s), str(s.get("nombre") or "")) for c in camps]
    log.info("campanas: %s %s retros a %s en %s", _quien(s), "dio permiso de" if b.valor else "quitó el permiso de", p["emp"], ",".join(camps))
    aviso = None if mail else "Sin correo capturado: se le reconoce por su nombre. Si no coincide con el de su cuenta de Microsoft, captura su correo de acceso."
    return {"ok": True, "lotes": lotes, "retros": _retros_de(p), "aviso": aviso}


class AltaLiderIn(BaseModel):
    emp: str
    pat: str = ""
    mat: str = ""
    nom: str = ""
    rol: str = ""                               # team_leader | supervisor | administrativo
    puesto: str = ""                            # solo administrativo (texto libre)
    ing: str = ""
    ent: str = ""
    sal: str = ""
    mail: str = ""


@router.post("/lideres/alta")
def alta_lider(a: AltaLiderIn, request: Request):
    """Alta a mano de una persona de Liderazgo y administración (administrativo, o Team Leader / Supervisor que no está fijo en ninguna campaña)."""
    s = _direccion(request)
    rol = {"team_leader": "Team Leader", "supervisor": "Supervisor", "administrativo": "Administrativo"}.get(a.rol.strip().lower(), a.rol)
    fila = {"emp": a.emp, "pat": a.pat, "mat": a.mat, "nom": a.nom, "rol": rol, "pos": a.puesto if rol == "Administrativo" else "", "ing": a.ing, "ent": a.ent, "sal": a.sal, "mail": a.mail}
    propios = {p["emp"]: p for p in store.personal(store.LIDER, con_bajas=True)}
    otros = {n: v for n, v in store.entradas().items() if any(x["slug"] != store.LIDER for x in v)}
    ya = {p["emp"]: p.get("dn") or p.get("cn") or p["emp"] for p in store.lideres(con_bajas=True) if p.get("origen") != "manual"}
    ctx = validar.Contexto(_hoy(), _conekta(), otros, propios, campana={}, correos=store.correos(), lider=True, lideres=ya)
    res = validar.validar_personal([fila], ctx)
    r = res[0]
    if r["er"] or r["datos"] is None:
        raise HTTPException(409, "; ".join(r["er"]) or "No se pudo validar a la persona.")
    resumen = {"cargadas": 1, "avisos": len(r["av"]), "errores": 0, "omitidas": 0}
    lid = store.agregar_personal(store.LIDER, "Liderazgo y administración", [{"clave": str(r["clave"]), "datos": r["datos"]}], _quien(s), str(s.get("nombre") or ""), "alta manual", resumen)
    log.info("campanas: %s dio de alta a %s en Liderazgo y administración (%s)", _quien(s), a.emp, r["datos"]["rol"])
    return {"ok": True, "lote": lid, "persona": r["datos"], "avisos": r["av"]}


class BajaLiderIn(BaseModel):
    emp: str
    fecha: str = ""
    motivo: str = ""
    campana: str = ""                           # vacío = de la empresa (todas sus campañas y su alta en Liderazgo); un slug = solo de esa campaña


def _lider(emp: Any, con_bajas: bool = False) -> Optional[Dict[str, Any]]:
    return next((x for x in store.lideres(con_bajas=con_bajas) if str(x["emp"]) == str(emp or "").strip()), None)


def _resto(slug: str, emp: str) -> Dict[str, int]:
    resto = {"agente": 0, "supervisor": 0}
    for x in store.personal(slug):
        if str(x["emp"]) != str(emp) and x["rol"] in resto:
            resto[x["rol"]] += 1
    return resto


@router.post("/lideres/baja")
def baja_lider(b: BajaLiderIn, request: Request):
    """Baja de cualquier persona de Liderazgo y administración (parche 18.16): la de alta manual, la que llegó por el layout de una campaña y el líder de Conekta.
    Sin `campana` sale de la empresa (todas sus campañas); con `campana` solo deja esa campaña."""
    s = _direccion(request)
    p = _lider(b.emp)
    if not p:
        raise HTTPException(404, "Esa persona no está vigente en Liderazgo y administración.")
    emp, base = str(p["emp"]), store.campana_base()
    camps = p.get("campanas") or []
    slugs = [c["slug"] for c in camps]
    destino = (b.campana or "").strip()
    if destino and destino not in slugs:
        raise HTTPException(409, "Esa persona no está en esa campaña.")
    manual = store.persona(store.LIDER, emp)
    acciones: List[tuple] = []                  # (qué, slug)
    if destino:
        if destino == base:
            acciones.append(("permiso" if next((c for c in camps if c["slug"] == base), {}).get("asignada") else "conekta", base))
        else:
            acciones.append(("campana", destino))
    else:
        if manual:
            acciones.append(("lider", store.LIDER))
        for c in camps:
            if c["slug"] == base:
                acciones.append(("permiso" if c.get("asignada") else "conekta", base))
            else:
                acciones.append(("campana", c["slug"]))
    if not acciones:
        raise HTTPException(409, "No hay nada que dar de baja de esa persona.")
    hoy = _hoy()
    alcance = "campana" if destino else "empresa"
    er, datos = validar.validar_baja({"ing": p.get("ing") or "", "rol": p.get("rol")}, {"fecha": b.fecha, "motivo": b.motivo, "alcance": alcance}, hoy, {"agente": 1, "supervisor": 1})
    if er:
        raise HTTPException(409, "; ".join(er))
    nombres = {k: (v.get("nombre") or k) for k, v in store.definidas().items()}
    for q, slug in acciones:                    # se valida todo antes de guardar nada
        if q == "campana":
            fila = store.persona(slug, emp)
            if fila:
                e2, _ = validar.validar_baja(fila, {"fecha": b.fecha, "motivo": b.motivo, "alcance": alcance}, hoy, _resto(slug, emp))
                if e2:
                    raise HTTPException(409, nombres.get(slug, slug) + ": " + "; ".join(e2))
    nombre = str(p.get("dn") or p.get("cn") or emp)
    lotes: List[int] = []
    aviso = None
    for q, slug in acciones:
        if q == "lider":
            lotes.append(store.dar_baja(store.LIDER, manual, datos, _quien(s), str(s.get("nombre") or "")))
        elif q == "campana":
            fila = store.persona(slug, emp)
            if fila:
                lotes.append(store.dar_baja(slug, fila, dict(datos, alcance=alcance), _quien(s), str(s.get("nombre") or "")))
        elif q == "conekta":
            r = cnk.dar_baja_lider(emp, nombre, datos, _quien(s), str(s.get("nombre") or ""))
            lotes.append(r["lote"])
            aviso = r.get("aviso")
        elif q == "permiso":
            lotes.append(store.fijar_permiso_retros(base, emp, nombre, str(p.get("mail") or ""), False, _quien(s), str(s.get("nombre") or "")))
    log.info("campanas: %s dio de baja a %s de Liderazgo y administración (%s, %s)", _quien(s), emp, datos["motivo"], destino or "empresa")
    return {"ok": True, "lote": lotes[0] if lotes else None, "lotes": lotes, "baja": datos, "aviso": aviso}


class EditarIn(BaseModel):
    """Lo que se puede cambiar de una persona ya dada de alta. Todo es opcional: solo se cambia lo que se manda. El rol no se edita (es otra persona en otro puesto)."""
    emp: str                                    # el No. de empleado con el que está guardada hoy
    nuevo_emp: str = ""                         # solo si se corrige el número
    pat: Optional[str] = None
    mat: Optional[str] = None
    nom: Optional[str] = None
    puesto: Optional[str] = None                # administrativo
    pos: Optional[List[str]] = None             # posiciones de un agente
    mail: Optional[str] = None
    ing: Optional[str] = None
    ent: Optional[str] = None
    sal: Optional[str] = None
    ci: Optional[str] = None
    cf: Optional[str] = None
    desde: str = ""                             # el horario nuevo rige a partir de esta fecha (vacío = hoy); lo anterior conserva el suyo
    campana_nueva: str = ""                     # cambio de campaña (parche 18.12): el slug de la campaña a la que pasa la persona (vacío = se queda)


def _contexto_edicion(slug: str, p: Dict[str, Any]) -> validar.Contexto:
    emp = str(p["emp"])
    propios = {x["emp"]: x for x in store.personal(slug, con_bajas=True) if str(x["emp"]) != emp}
    correos = {m: n for m, n in store.correos().items() if str(n) != emp}
    if slug == store.LIDER:
        otros = {n: v for n, v in store.entradas().items() if any(x["slug"] != store.LIDER for x in v)}
        ya = {x["emp"]: x.get("dn") or x.get("cn") or x["emp"] for x in store.lideres(con_bajas=True) if x.get("origen") != "manual"}
        return validar.Contexto(_hoy(), _conekta(), otros, propios, campana={}, correos=correos, lider=True, lideres=ya)
    otros = {n: [x for x in v if x["slug"] != slug] for n, v in store.entradas().items()}
    otros = {n: v for n, v in otros.items() if v}
    return validar.Contexto(_hoy(), _conekta(), otros, propios, campana=store.definidas()[slug], correos=correos)


def _contexto_mudanza(origen: str, destino: str, p: Dict[str, Any]) -> validar.Contexto:
    """Contexto de validación en la campaña de DESTINO: su personal, y los números de las demás campañas (ni la de origen ni la de destino cuentan como «otra»)."""
    emp = str(p["emp"])
    propios = {x["emp"]: x for x in store.personal(destino, con_bajas=True)}
    correos = {m: n for m, n in store.correos().items() if str(n) != emp}
    otros = {n: [x for x in v if x["slug"] not in (origen, destino)] for n, v in store.entradas().items()}
    otros = {n: v for n, v in otros.items() if v}
    return validar.Contexto(_hoy(), _conekta(), otros, propios, campana=store.definidas()[destino], correos=correos)


def _editar(slug: str, b: EditarIn, s: dict) -> Dict[str, Any]:
    p = store.persona(slug, b.emp)
    if not p:
        raise HTTPException(404, "Esa persona no está vigente aquí." if slug != store.LIDER else
                            "Esa persona no es de alta manual en Liderazgo: los Team Leaders y Supervisores de una campaña se editan desde su campaña.")
    nuevo = (b.nuevo_emp or "").strip()
    if nuevo and nuevo != str(p["emp"]) and len(store.entradas().get(str(p["emp"]), [])) > 1:
        raise HTTPException(409, "Esa persona está en más de una campaña: el cambio de No. de empleado hay que hacerlo con cuidado en cada una. Pídeselo a TI.")
    destino = (b.campana_nueva or "").strip()
    if destino and destino == slug:
        destino = ""
    if destino:
        if slug == store.LIDER:
            raise HTTPException(409, "Las personas de Liderazgo y administración no pertenecen a una campaña: no se pueden cambiar de campaña.")
        if destino not in store.definidas():
            raise HTTPException(409, "Esa campaña de destino todavía no existe: créala primero con «Nueva campaña». (Pasar a alguien a Conekta se hace desde Conekta, con un alta.)")
        if any(str(x["emp"]) == str(p["emp"]) for x in store.personal(destino, con_bajas=True)):
            raise HTTPException(409, "Esa persona ya aparece en la campaña de destino.")
        if p.get("rol") in ("agente", "supervisor") and store.sin_responsable(slug, sin_emp=str(p["emp"])):
            raise HTTPException(409, "La campaña de origen se quedaría sin ningún Agente ni Supervisor. Da de alta a otra persona antes de moverla.")
    cambios = {k: getattr(b, k) for k in edicion.CAMPOS}
    ctx = _contexto_mudanza(slug, destino, p) if destino else _contexto_edicion(slug, p)
    if destino and p.get("rol") == "agente" and cambios.get("pos") is None:        # la posición de origen no tiene por qué existir en el destino: se valida con la que traiga
        cambios["pos"] = list(p.get("pos") or [])
    r = edicion.preparar(p, cambios, nuevo if nuevo != str(p["emp"]) else "", b.desde, ctx, _hoy(), destino)
    if r["er"] or r["datos"] is None:
        raise HTTPException(409, "; ".join(r["er"]) or "No se pudo validar la edición.")
    datos = r["datos"]
    if destino:
        nombre_d = store.definidas()[destino]["nombre"]
        nombre_o = store.definidas()[slug]["nombre"]
        extra = f"de {nombre_o} a {nombre_d}"
        fila_o = [{"clave": str(p["emp"]), "datos": {"emp": str(p["emp"]), "movida_a": str(datos["emp"]), "campana_nueva": destino}}]
        filas_d = [{"clave": str(datos["emp"]), "datos": datos}]
        ids = store.mover_personal(slug, nombre_o, destino, nombre_d, fila_o, filas_d, _quien(s), str(s.get("nombre") or ""), edicion.detalle(p, r["cambio"], extra))
        log.info("campanas: %s cambió a %s de %s a %s (%s)", _quien(s), p["emp"], slug, destino, ", ".join(r["cambio"]))
        _avisar_mudanza(slug, destino)
        return {"ok": True, "lote": ids["destino"], "lotes": [ids["origen"], ids["destino"]], "persona": datos, "avisos": r["av"], "cambio": r["cambio"], "campana": destino}
    nombre = "Liderazgo y administración" if slug == store.LIDER else store.definidas()[slug]["nombre"]
    lid = store.editar_personal(slug, nombre, r["filas"], _quien(s), str(s.get("nombre") or ""), edicion.detalle(p, r["cambio"]))
    log.info("campanas: %s editó a %s en %s (%s)", _quien(s), p["emp"], slug, ", ".join(r["cambio"]))
    _renombra_asistencia(slug, p, r["datos"], r["cambio"])
    return {"ok": True, "lote": lid, "persona": r["datos"], "avisos": r["av"], "cambio": r["cambio"]}


def _renombra_asistencia(slug: str, antes: Dict[str, Any], datos: Optional[Dict[str, Any]], cambio: List[str]) -> None:
    """Parche 18.28: si cambió el nombre, lo capturado en Asistencia con el nombre anterior pasa al nuevo (si no, el nombre nuevo sale con un renglón vacío)."""
    if not any(c in cambio for c in ("nom", "pat", "mat", "dn")) or not datos:
        return
    try:
        from app.asistencia import store as astore
        nuevo = str(datos.get("dn") or datos.get("cn") or "").strip()
        viejo = str(antes.get("dn") or antes.get("cn") or "").strip()
        if nuevo and viejo:
            astore.fusionar_nombres(slug, [(viejo, nuevo, str(datos.get("emp") or antes.get("emp") or ""))], "renombre en Equipo")
    except Exception:                                                              # noqa: BLE001
        log.exception("campanas: no se pudo pasar lo capturado de %s a su nombre nuevo", antes.get("emp"))


def _avisar_mudanza(origen: str, destino: str) -> None:
    """Las listas de números del biométrico y de asistencia de ambas campañas se vuelven a leer (el caché de checadas se arma con el personal de cada campaña)."""
    try:
        from app.checadas import mapping
        for sl in (origen, destino):
            fn = getattr(mapping, "invalidar", None)
            if fn:
                fn(sl) if fn.__code__.co_argcount else fn()
    except Exception:                                                              # noqa: BLE001
        log.debug("campanas: sin caché de checadas que invalidar", exc_info=True)


def _adoptar_conekta(p: Dict[str, Any], b: EditarIn, s: dict) -> Dict[str, Any]:
    """Edición de un líder que solo existe en la hoja Agentes de Conekta (parche 18.16): como la hoja no se toca desde el dash, lo capturado se guarda como su ficha en
    Liderazgo y administración (el mismo almacén de las altas manuales), que manda sobre lo que traiga la hoja; sigue cubriendo Conekta."""
    emp = str(p["emp"])
    if (b.nuevo_emp or "").strip() and (b.nuevo_emp or "").strip() != emp:
        raise HTTPException(409, "El No. de empleado de quien viene de la hoja Agentes de Conekta se cambia en la hoja.")
    base = {k: p.get(k) for k in ("emp", "dn", "cn", "pat", "mat", "nom", "rol", "ing", "mail", "ent", "sal", "hh")}
    base["pos"] = []
    propios = {x["emp"]: x for x in store.personal(store.LIDER, con_bajas=True) if str(x["emp"]) != emp}
    correos = {m: n for m, n in store.correos().items() if str(n) != emp}
    otros = {n: v for n, v in store.entradas().items() if any(x["slug"] != store.LIDER for x in v)}
    ya = {x["emp"]: x.get("dn") or x.get("cn") or x["emp"] for x in store.lideres(con_bajas=True) if x.get("origen") != "manual" and str(x["emp"]) != emp}
    ctx = validar.Contexto(_hoy(), _conekta(), otros, propios, campana={}, correos=correos, lider=True, lideres=ya)
    cambios = {k: getattr(b, k) for k in edicion.CAMPOS}
    r = edicion.preparar(base, cambios, "", b.desde, ctx, _hoy())
    if r["er"] or r["datos"] is None:
        raise HTTPException(409, "; ".join(r["er"]) or "No se pudo validar la edición.")
    lid = store.editar_personal(store.LIDER, "Liderazgo y administración", r["filas"], _quien(s), str(s.get("nombre") or ""), edicion.detalle(base, r["cambio"]))
    log.info("campanas: %s editó a %s (líder de Conekta) en Liderazgo y administración (%s)", _quien(s), emp, ", ".join(r["cambio"]))
    return {"ok": True, "lote": lid, "persona": r["datos"], "avisos": r["av"], "cambio": r["cambio"]}


@router.post("/lideres/editar")
def editar_lider(b: EditarIn, request: Request):
    """Edita a cualquier persona de Liderazgo y administración (parche 18.16). La de alta manual, aquí mismo; la que llegó por el layout de una campaña, en la fila de cada
    campaña que cubre; el líder de Conekta, en su ficha de Liderazgo (la hoja Agentes no se toca)."""
    s = _direccion(request)
    emp = str(b.emp or "").strip()
    if store.persona(store.LIDER, emp):
        return _editar(store.LIDER, b, s)
    p = _lider(emp)
    if not p:
        raise HTTPException(404, "Esa persona no está vigente en Liderazgo y administración.")
    dash = [c["slug"] for c in (p.get("campanas") or []) if c["slug"] in store.definidas()]
    if dash:
        b.campana_nueva = ""                                                       # las campañas se manejan con «Asignar» y «Quitar» (/lideres/campana)
        res = None
        for slug in dash:
            res = _editar(slug, b, s)
        return res
    return _adoptar_conekta(p, b, s)


class CampanaLiderIn(BaseModel):
    emp: str
    campana: str
    accion: str                                 # asignar | quitar
    rol: str = "supervisor"                     # team_leader | supervisor (el que tendrá en esa campaña)


@router.post("/lideres/campana")
def campana_lider(b: CampanaLiderIn, request: Request):
    """Asigna a una persona de Liderazgo a una campaña (como Team Leader o Supervisor) o la quita de ella (parche 18.16). Para cambiarla de campaña: asignar la nueva y quitar la anterior."""
    s = _direccion(request)
    p = _lider(b.emp)
    if not p:
        raise HTTPException(404, "Esa persona no está vigente en Liderazgo y administración.")
    emp, base, quien, qn = str(p["emp"]), store.campana_base(), _quien(s), str(s.get("nombre") or "")
    camp = (b.campana or "").strip()
    nombre = str(p.get("dn") or p.get("cn") or emp)
    en = next((c for c in (p.get("campanas") or []) if c["slug"] == camp), None)
    if b.accion not in ("asignar", "quitar"):
        raise HTTPException(400, "Acción desconocida.")
    if camp != base and camp not in store.definidas():
        raise HTTPException(404, "No existe esa campaña.")
    nombre_c = "Conekta" if camp == base else store.definidas()[camp]["nombre"]
    if b.accion == "quitar":
        if not en:
            raise HTTPException(409, "Esa persona no está en " + nombre_c + ".")
        if camp == base:
            if not en.get("asignada"):
                raise HTTPException(409, "Viene de la hoja Agentes de Conekta: para sacarla de Conekta hay que darla de baja o cambiar su puesto en la hoja.")
            lid = store.fijar_permiso_retros(base, emp, nombre, str(p.get("mail") or ""), False, quien, qn)
        else:
            fila = store.persona(camp, emp)
            if not fila:
                raise HTTPException(409, "Esa persona no está vigente en " + nombre_c + ".")
            er, datos = validar.validar_baja(fila, {"fecha": _hoy().isoformat(), "motivo": "Cambio de campaña", "alcance": "campana"}, _hoy(), _resto(camp, emp))
            if er:
                raise HTTPException(409, nombre_c + ": " + "; ".join(er))
            lid = store.dar_baja(camp, fila, datos, quien, qn)
        log.info("campanas: %s quitó a %s de %s", quien, emp, camp)
        return {"ok": True, "lote": lid}
    rol = {"team_leader": "team_leader", "supervisor": "supervisor"}.get((b.rol or "").strip().lower())
    if not rol:
        raise HTTPException(409, "Elige el rol en la campaña: Team Leader o Supervisor.")
    if en:
        raise HTTPException(409, "Esa persona ya está en " + nombre_c + ".")
    if camp == base:
        lid = store.fijar_permiso_retros(base, emp, nombre, str(p.get("mail") or ""), True, quien, qn, rol=rol)
        log.info("campanas: %s asignó a %s a Conekta (%s)", quien, emp, rol)
        return {"ok": True, "lote": lid}
    previa = store.persona(camp, emp, con_bajas=True)
    if previa and previa.get("baja"):                                              # estuvo en esa campaña y salió: se reactiva en lugar de duplicarla
        n = store.reactivar_campanas(emp, quien, slug=camp, nota="Reasignada desde Liderazgo y administración")
        log.info("campanas: %s reasignó a %s a %s", quien, emp, camp)
        return {"ok": True, "lote": None, "lotes": n}
    faltan = [t for t, v in (("su correo", p.get("mail")), ("su horario de entrada y salida", p.get("ent") and p.get("sal")), ("su fecha de ingreso", p.get("ing"))) if not v]
    if faltan:
        raise HTTPException(409, "Antes de asignarla falta capturar " + ", ".join(faltan) + ": ábrela con el lápiz y complétalo.")
    fila = {"emp": emp, "pat": p.get("pat") or "", "mat": p.get("mat") or "", "nom": p.get("nom") or "", "rol": store.ROL_TEXTO[rol], "ing": p.get("ing") or "",
            "ent": p.get("ent") or "", "sal": p.get("sal") or "", "mail": p.get("mail") or ""}
    propios = {x["emp"]: x for x in store.personal(camp, con_bajas=True)}
    otros = {n: [x for x in v if x["slug"] != camp] for n, v in store.entradas().items()}
    otros = {n: v for n, v in otros.items() if v}
    correos = {m: n for m, n in store.correos().items() if str(n) != emp}
    ctx = validar.Contexto(_hoy(), _conekta(), otros, propios, campana=store.definidas()[camp], correos=correos)
    r = validar.validar_personal([fila], ctx)[0]
    if r["er"] or r["datos"] is None:
        raise HTTPException(409, "; ".join(r["er"]) or "No se pudo validar la asignación.")
    datos = dict(r["datos"])
    if p.get("hh"):
        datos["hh"] = p["hh"]
    resumen = {"cargadas": 1, "avisos": len(r["av"]), "errores": 0, "omitidas": 0}
    lid = store.agregar_personal(camp, nombre_c, [{"clave": emp, "datos": datos}], quien, qn, "asignación desde Liderazgo", resumen)
    log.info("campanas: %s asignó a %s a %s (%s)", quien, emp, camp, rol)
    return {"ok": True, "lote": lid, "avisos": r["av"]}


class BajaIn(BaseModel):
    emp: str
    fecha: str = ""
    motivo: str = ""
    alcance: str = ""                           # campana | empresa (los líderes eligen; un agente siempre es de la empresa)


class ReactivarLiderIn(BaseModel):
    emp: str


@router.post("/lideres/reactivar")
def reactivar_lider(b: ReactivarLiderIn, request: Request):
    s = _direccion(request)
    p = _lider(b.emp, con_bajas=True)
    if not p or not p.get("baja"):
        raise HTTPException(404, "Esa persona no tiene una baja que reactivar.")
    n = store.reactivar_campanas(b.emp, _quien(s)) + cnk.reactivar_lider(b.emp, _quien(s))
    if not n:
        raise HTTPException(404, "Esa persona no tiene una baja hecha desde el dashboard que reactivar.")
    log.info("campanas: %s reactivó a %s en Liderazgo y administración", _quien(s), b.emp)
    return {"ok": True, "lotes": n}


# ------------------------------------------------------------------ Equipo de Conekta (parche 18.11): el mismo panel que las demás campañas
@router.get("/conekta/personal")
def personal_conekta(request: Request):
    _sesion(request)
    try:
        from app.checadas import store as cstore
        cache = cstore.load_cache(store.campana_base()) or {}
    except Exception:                                                              # noqa: BLE001
        cache = {}
    est = _estado_cuentas()
    out = []
    for p in cnk.personal():
        q = dict(p)
        q["conexion"] = _conexion(store.campana_base(), p, cache, est)
        if p.get("rol") in ("team_leader", "supervisor"):
            q["retros"] = permisos.estado_persona(store.campana_base(), str(p.get("dn") or p.get("cn") or ""), str(p.get("mail") or ""))
        out.append(q)
    return {"slug": store.campana_base(), "personal": out, "ed": bool(db.activo())}


class EditarConektaIn(EditarIn):
    pass


@router.post("/conekta/editar")
def editar_conekta(b: EditarConektaIn, request: Request):
    """Edita a una persona del equipo de Conekta. De la hoja Agentes: su horario. De las altas del dashboard: todo."""
    s = _creador(request)
    if not db.activo():
        raise HTTPException(503, "Sin base de datos de la bitácora no se pueden guardar cambios.")
    p = cnk.persona(b.emp)
    if not p:
        raise HTTPException(404, "Esa persona no está en el equipo de Conekta.")
    if p.get("baja") and not p["baja"].get("futura"):
        raise HTTPException(409, "Esa persona está dada de baja: reactívala para editarla.")
    if (b.campana_nueva or "").strip():
        raise HTTPException(409, "A una persona de Conekta no se le cambia la campaña desde aquí: dala de baja en Conekta y dala de alta en la otra campaña.")
    cambios = {k: getattr(b, k) for k in edicion.CAMPOS}
    r = cnk.editar(p, cambios, (b.nuevo_emp or "").strip(), b.desde, _quien(s), str(s.get("nombre") or ""))
    if r.get("er"):
        raise HTTPException(409, "; ".join(r["er"]))
    log.info("campanas: %s editó a %s en Conekta (%s)", _quien(s), p["emp"], ", ".join(r["cambio"]))
    return r


@router.post("/conekta/baja")
def baja_conekta(b: BajaIn, request: Request):
    s = _creador(request)
    if not db.activo():
        raise HTTPException(503, "Sin base de datos de la bitácora no se pueden guardar cambios.")
    p = cnk.persona(b.emp)
    if not p or (p.get("baja") and not p["baja"].get("futura")):
        raise HTTPException(404, "Esa persona no está vigente en Conekta.")
    r = cnk.dar_baja(p, b.fecha, b.motivo, _quien(s), str(s.get("nombre") or ""))
    if r.get("er"):
        raise HTTPException(409, "; ".join(r["er"]))
    log.info("campanas: %s dio de baja a %s de Conekta (%s)", _quien(s), p["emp"], r["baja"]["motivo"])
    return r


@router.post("/conekta/reactivar")
def reactivar_conekta(b: ReactivarLiderIn, request: Request):
    s = _creador(request)
    p = cnk.persona(b.emp)
    if not p or not (p.get("baja") or {}).get("lote"):
        raise HTTPException(404, "Esa persona no tiene una baja hecha desde Equipo que reactivar. Si la baja viene de la hoja Agentes de la bitácora, se quita allá.")
    n = cnk.reactivar(p, _quien(s))
    log.info("campanas: %s reactivó a %s en Conekta", _quien(s), b.emp)
    return {"ok": True, "lotes": n}


@router.get("/{slug}/personal")
def personal(slug: str, request: Request):
    s = _sesion(request)
    if slug not in store.definidas():
        raise HTTPException(404, "No existe esa campaña.")
    try:
        from app.checadas import store as cstore
        cache = cstore.load_cache(slug) or {}
    except Exception:                                                              # noqa: BLE001
        cache = {}
    est = _estado_cuentas()
    out = []
    es_dir = s.get("perfil") == Perfil.DIRECCION.value
    for p in store.personal(slug, con_bajas=True):
        if not es_dir and p.get("baja") and not (p["baja"] or {}).get("futura"):    # 19.0.3: las bajas solo las ve Dirección (Ramsés y Jeremy)
            continue
        q = dict(p)
        q["conexion"] = _conexion(slug, p, cache, est)
        if p.get("rol") in ("team_leader", "supervisor"):
            q["retros"] = permisos.estado_persona(slug, str(p.get("dn") or p.get("cn") or ""), str(p.get("mail") or ""))
        out.append(q)
    return {"slug": slug, "personal": out}


# ------------------------------------------------------------------ leer el .xlsx del layout
@router.post("/leer")
async def leer(request: Request, archivo: UploadFile = File(...)):
    """Lee el .xlsx de la plantilla (en el servidor, openpyxl) y devuelve las filas ya con las claves del layout. No guarda nada."""
    _creador(request)
    datos = await archivo.read(MAX_XLSX + 1)
    if len(datos) > MAX_XLSX:
        raise HTTPException(413, "El archivo pesa más de 8 MB.")

    def _leer():
        import openpyxl
        from app.routers.bitacora import _celda
        wb = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
        hoja = None
        for ws in wb.worksheets:
            if ws.sheet_state == "visible":
                primera = next(ws.iter_rows(values_only=True), None) or ()
                if sum(1 for h in primera if validar.clave_columna(h)) >= 4:
                    hoja = ws
                    break
        if hoja is None:
            raise ValueError("no encontré la hoja de personal")
        filas_x = hoja.iter_rows(values_only=True)
        head = next(filas_x)
        cols = [validar.clave_columna(h) for h in head]
        falt = [k for k in ("emp", "pat", "nom", "rol") if k not in cols]
        if falt:
            raise ValueError("faltan columnas")
        out: List[Dict[str, Any]] = []
        ejemplos = 0
        ej_ids = {"100001", "100002", "100003"}
        for i, r in enumerate(filas_x, start=2):
            if len(out) > MAX_FILAS:
                raise ValueError("demasiadas filas")
            celdas = [_celda(c) for c in r]
            if not any(celdas):
                continue
            fila = {"_fila": i}
            for k, v in zip(cols, celdas):
                if k:
                    fila[k] = v
            if fila.get("emp") in ej_ids and str(fila.get("mail", "")).endswith("@ejemplo.com") or (fila.get("emp") == "100003" and fila.get("nom") == "María Fernanda"):
                ejemplos += 1                                                          # fila de ejemplo de la plantilla: se omite
                continue
            out.append(fila)
        return {"filas": out, "hoja": hoja.title, "ejemplos_omitidos": ejemplos}
    try:
        return await asyncio.to_thread(_leer)
    except ValueError as e:
        raise HTTPException(400, f"No pude usar ese archivo: {e}. Descarga la plantilla y llénala sin cambiar los encabezados.")
    except Exception:                                                              # noqa: BLE001
        raise HTTPException(400, "No pude leer ese archivo como Excel (.xlsx).")


# ------------------------------------------------------------------ revisar y confirmar
class CampanaIn(BaseModel):
    nombre: str = ""
    slug: str = ""
    cliente: str = ""
    tipo: str = "CC"
    descripcion: str = ""
    inicio: str = ""                                   # inicio de operación (se llama «inicio» por compatibilidad con 18.5)
    inicio_operacion: str = ""
    plantilla_contratada: Optional[str] = None
    contrato: Optional[Dict[str, Any]] = None          # {archivo, subido}: solo el nombre del archivo; el PDF no se guarda en el servidor
    indefinido: bool = False
    inicio_contrato: str = ""
    fin_contrato: str = ""
    posiciones: List[str] = Field(default_factory=list)
    multi: bool = False


class Alta(BaseModel):
    modo: str = "crear"                         # crear | personal
    campana: Optional[CampanaIn] = None         # para modo crear
    slug: str = ""                              # para modo personal
    filas: List[Dict[str, Any]] = Field(default_factory=list)
    archivo: str = "captura"
    dup: str = "omitir"                         # omitir | actualizar | detener   (personal que ya está en la campaña)
    err: Optional[str] = None                   # buenas | nada  (por omisión: crear = nada, personal = buenas)


def _conekta() -> Dict[str, str]:
    h = agentes.de_conekta()
    return {n: a["nombre"] for n, a in h.items()}


def _preparar(a: Alta) -> Dict[str, Any]:
    if a.modo not in ("crear", "personal"):
        raise HTTPException(400, "Modo desconocido.")
    if len(a.filas) > MAX_FILAS:
        raise HTTPException(413, f"Máximo {MAX_FILAS} filas por carga.")
    hoy = _hoy()
    defs = store.definidas()
    if a.modo == "crear":
        c_er, c_av, datos = validar.validar_campana(a.campana.model_dump() if a.campana else {}, hoy, existentes=set(defs))
        slug, nombre = (datos or {}).get("slug") or "", (datos or {}).get("nombre") or ""
        propios: Dict[str, Dict[str, Any]] = {}
        pc = (datos or {}).get("plantilla_contratada")
    else:
        d = defs.get(a.slug)
        if not d:
            raise HTTPException(404, "No existe esa campaña.")
        c_er, c_av, datos, slug, nombre = [], [], d, a.slug, d["nombre"]
        propios = {p["emp"]: p for p in store.personal(slug, con_bajas=True)}
        pc = d.get("plantilla_contratada")
    otros = {n: [x for x in v if x["slug"] != slug] for n, v in store.entradas().items()}
    otros = {n: v for n, v in otros.items() if v}
    ctx = validar.Contexto(hoy, _conekta(), otros, propios, campana=datos, correos=store.correos())
    res = validar.validar_personal(a.filas, ctx)
    err = a.err or ("nada" if a.modo == "crear" else "buenas")
    con = bval.conteo(res, a.dup, err)
    roles = validar.resumen_roles(res, ctx, pc)
    if a.modo == "crear" and not a.filas:                                           # la regla de Jeremy: no hay campaña sin al menos un agente o un supervisor
        con["bloq"] = roles["bloq"]
    elif not con["bloq"] and roles["bloq"]:
        con["bloq"] = roles["bloq"]
    return {"datos": datos, "slug": slug, "nombre": nombre, "c_er": c_er, "c_av": c_av, "res": res, "con": con, "roles": roles, "err": err}


def _resumen_filas(res: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in res:
        d = r["datos"]
        out.append({"n": r["n"], "st": r["st"], "er": r["er"], "av": r["av"], "emp": (d or r["v"]).get("emp"), "nombre": d["dn"] if d else "",
                    "rol": store.ROL_TEXTO.get(d["rol"]) if d else "", "pos": ", ".join(d["pos"]) if d and d.get("pos") else (r["v"].get("pos") or ""), "mail": (d or {}).get("mail") or "",
                    "horario": (f"{d['ent']}–{d['sal']}" if d and d.get("ent") and d.get("sal") else "")})
    return out


@router.post("/revisar")
def revisar(a: Alta, request: Request):
    _creador(request)
    p = _preparar(a)
    return {"campana": p["datos"], "campana_er": p["c_er"], "campana_av": p["c_av"], "conteo": p["con"], "filas": _resumen_filas(p["res"]), "roles": p["roles"]}


@router.post("/confirmar")
def confirmar(a: Alta, request: Request):
    s = _creador(request)
    p = _preparar(a)
    con = p["con"]
    if p["c_er"]:
        raise HTTPException(409, detail={"mensaje": "La campaña tiene errores: " + "; ".join(p["c_er"]), "conteo": con})
    if con["bloq"]:
        raise HTTPException(409, detail={"mensaje": con["bloq"], "conteo": con})
    elegidas = [r for r in p["res"] if r["datos"] is not None and (r["st"] in ("ok", "aviso") or (r["st"] == "existe" and a.dup == "actualizar"))]
    por_clave: Dict[str, Dict[str, Any]] = {}
    for r in elegidas:
        por_clave[str(r["clave"])] = r                                              # misma llave dos veces en el archivo (no pasa: es error): queda la última
    filas = [{"clave": k, "datos": r["datos"]} for k, r in por_clave.items()]
    resumen = {"cargadas": len(filas), "avisos": con["aviso"], "errores": con["error"], "omitidas": max(0, con["all"] - len(filas)),
               "agentes": p["roles"]["agentes"], "team_leaders": p["roles"]["team_leaders"], "supervisores": p["roles"]["supervisores"]}
    if a.modo == "crear":
        ids = store.crear(p["datos"], filas, _quien(s), str(s.get("nombre") or ""), a.archivo, resumen)
        log.info("campanas: %s creó la campaña %s con %d persona(s)", _quien(s), p["slug"], len(filas))
        return {"slug": p["slug"], "lotes": [ids["campana"], ids["personal"]], "cargadas": len(filas), "resumen": resumen, "roles": p["roles"]}
    if not filas:
        raise HTTPException(409, detail={"mensaje": "No hay filas para cargar.", "conteo": con})
    lid = store.agregar_personal(p["slug"], p["nombre"], filas, _quien(s), str(s.get("nombre") or ""), a.archivo, resumen)
    log.info("campanas: %s cargó %d persona(s) a %s", _quien(s), len(filas), p["slug"])
    return {"slug": p["slug"], "lotes": [lid], "cargadas": len(filas), "resumen": resumen, "roles": p["roles"]}


@router.post("/{slug}/deshacer")
def deshacer(slug: str, request: Request):
    s = _creador(request)
    if slug not in store.definidas():
        raise HTTPException(404, "No existe esa campaña.")
    motivo = store.uso(slug)                                                    # parche 18.15: ya no bloquea; solo se avisa qué se conserva (no se borra ningún dato)
    n = store.deshacer(slug, _quien(s))
    log.info("campanas: %s eliminó la campaña %s (%d lote(s))%s", _quien(s), slug, n, f" [{motivo}]" if motivo else "")
    return {"ok": True, "lotes": n, "conserva": motivo}


@router.post("/{slug}/baja")
def baja(slug: str, b: BajaIn, request: Request):
    s = _creador(request)
    if slug not in store.definidas():
        raise HTTPException(404, "No existe esa campaña.")
    p = store.persona(slug, b.emp)
    if not p:
        raise HTTPException(404, "Esa persona no está vigente en la campaña.")
    resto = {"agente": 0, "supervisor": 0}
    for x in store.personal(slug):
        if str(x["emp"]) != str(b.emp) and x["rol"] in resto:
            resto[x["rol"]] += 1
    er, datos = validar.validar_baja(p, b.model_dump(), _hoy(), resto)
    if er:
        raise HTTPException(409, "; ".join(er))
    lid = store.dar_baja(slug, p, datos, _quien(s), str(s.get("nombre") or ""))
    log.info("campanas: %s dio de baja a %s de %s (%s)", _quien(s), b.emp, slug, datos["motivo"])
    return {"ok": True, "lote": lid, "baja": datos}


@router.post("/{slug}/reactivar")
def reactivar_persona(slug: str, b: ReactivarLiderIn, request: Request):
    """Reactiva a una persona dada de baja en una campaña dada de alta desde el dashboard (también cancela una baja programada). Vuelve con los datos que tenía
    (nombre, No. de empleado, horario y comida): no hay que darla de alta otra vez. Quien da de alta y de baja (Jeremy y Ramsés) puede reactivar."""
    s = _creador(request)
    if slug not in store.definidas():
        raise HTTPException(404, "No existe esa campaña.")
    p = next((x for x in store.personal(slug, con_bajas=True) if str(x["emp"]) == str(b.emp)), None)
    if not p or not p.get("baja"):
        raise HTTPException(404, "Esa persona no tiene una baja que reactivar en esta campaña.")
    campana_sola = (p["baja"].get("alcance") or "") == "campana"
    n = store.reactivar_campanas(b.emp, _quien(s), slug if campana_sola else None, nota="Reactivada desde Equipo")
    if not n:
        raise HTTPException(404, "Esa baja no se hizo desde el dashboard (viene de la empresa): se reactiva donde se registró.")
    log.info("campanas: %s reactivó a %s en %s", _quien(s), b.emp, slug)
    return {"ok": True, "lotes": n}


@router.post("/{slug}/editar")
def editar_persona(slug: str, b: EditarIn, request: Request):
    """Edita a una persona de una campaña dada de alta desde el dashboard. Quien puede dar de alta y de baja (Jeremy y Ramsés) puede editar."""
    s = _creador(request)
    if slug not in store.definidas():
        raise HTTPException(404, "No existe esa campaña.")
    return _editar(slug, b, s)


class ConfigIn(BaseModel):
    contrato: Optional[Dict[str, Any]] = None
    indefinido: Optional[bool] = None
    inicio_contrato: Optional[str] = None
    fin_contrato: Optional[str] = None
    plantilla_contratada: Optional[str] = None
    inicio_operacion: Optional[str] = None
    posiciones: Optional[List[str]] = None
    multi: Optional[bool] = None


@router.post("/{slug}/config")
def config_campana(slug: str, c: ConfigIn, request: Request):
    s = _creador(request)
    d = store.definidas().get(slug)
    if not d:
        raise HTTPException(404, "No existe esa campaña.")
    nuevo = dict(d)
    for k, v in c.model_dump(exclude_none=True).items():
        nuevo[k] = v
    nuevo.setdefault("inicio", nuevo.get("inicio_operacion"))
    if c.inicio_operacion:
        nuevo["inicio"] = c.inicio_operacion
    if c.posiciones is not None:                                                   # no se quita una posición que alguien ya usa
        en_uso = {x.lower() for p in store.personal(slug, con_bajas=True) for x in (p.get("pos") or [])}
        quedan = {x.lower() for x in validar.posiciones_de(c.posiciones)}
        usadas = sorted(x for x in en_uso if x not in quedan)
        if usadas:
            raise HTTPException(409, "No se puede quitar una posición con personal asignado: " + ", ".join(usadas))
    c_er, c_av, datos = validar.validar_campana(dict(nuevo, slug=slug, nombre=d["nombre"]), _hoy(), existentes=None)
    if c_er:
        raise HTTPException(409, "; ".join(c_er))
    datos["slug"] = slug
    lid = store.actualizar(slug, datos, _quien(s), str(s.get("nombre") or ""))
    log.info("campanas: %s actualizó la configuración de %s", _quien(s), slug)
    return {"ok": True, "lote": lid, "campana": _publica(dict(datos, lote=lid))}
