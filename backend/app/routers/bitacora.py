"""
Cargas por plantilla y altas de personal — base `bitacora` (PostgreSQL).

Todo el módulo se apaga solo si no hay BITACORA_DB_URL (los endpoints contestan 503 {"activo": false} y el dashboard no muestra
los botones de carga). El servidor revalida SIEMPRE lo que manda el navegador: la validación del cuadro de carga es solo ayuda
visual; lo que se guarda es lo que valida app/bitacora/validar.py aquí.

Quién puede qué:
  - Cargar (KPIs, Tickets, Calidad, Altas), ver el estado y bajar el catálogo: Supervisor y Dirección.
  - Historial de cargas: Jeremy (Head de Q.A.) ve todo; un Supervisor ve solo las cargas de las campañas dadas de alta donde es supervisor (Janet, en Mesa de
    Facturación). Deshacer una carga: Jeremy cualquiera; un Supervisor solo la suya.
  - Cierre / reapertura de mes y plantilla contratada: Dirección.
"""
import asyncio
import datetime as dt
import json
import logging
import os
from collections import Counter
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from app.access.profiles import JEREMY_EMAIL, Perfil
from app.bitacora import db, overlay, recalculo, retro_avisos, store, validar
from app.config import config

router = APIRouter(prefix="/api/bitacora", tags=["bitacora"])
log = logging.getLogger("bitacora.router")

MODULOS = {"kpis", "tickets", "calex", "caltc", "altas"}
_LOTE_MODULO = {"kpis": "kpis", "tickets": "tickets", "calex": "calidad", "caltc": "calidad", "altas": "altas"}
_NOMBRE = {"kpis": "KPIs Diarios", "tickets": "Tickets Diarios", "calex": "Calidad Interna · Experts", "caltc": "Calidad Interna · Tech Champs", "altas": "Altas de personal"}
MAX_FILAS = 5000


def _hoy() -> dt.date:
    return dt.datetime.now(ZoneInfo(config.timezone)).date()


def _sesion(request: Request) -> dict:
    s = request.session
    if "correo" not in s:
        raise HTTPException(401, "Sin sesión iniciada.")
    if s.get("perfil") not in (Perfil.SUPERVISOR.value, Perfil.DIRECCION.value):
        raise HTTPException(403, "Tu perfil no puede usar las cargas.")
    if not db.activo():
        raise HTTPException(503, detail={"activo": False, "mensaje": "Las cargas desde el dashboard no están activas en este servidor (falta BITACORA_DB_URL)."})
    return s


def _sesion_retros(request: Request) -> dict:
    """Igual que _sesion pero sin exigir la base `bitacora`: las retros tienen su propio almacén (db.retros_tx)."""
    s = request.session
    if "correo" not in s:
        raise HTTPException(401, "Sin sesión iniciada.")
    if s.get("perfil") not in (Perfil.SUPERVISOR.value, Perfil.DIRECCION.value):
        raise HTTPException(403, "Tu perfil no puede usar las retros.")
    return s


def _es_jeremy(s: dict) -> bool:
    return str(s.get("correo", "")).lower() == JEREMY_EMAIL


CIERRES_CORREOS_POR_OMISION = "jeremy.resendiz@grupocsi.com,ramses.sanchez@grupocsi.com,mariana.ramirez@grupocsi.com,adrian.vazquez@grupocsi.com"


def _puede_cierres(s: dict) -> bool:
    """Quién ve el Historial de cargas de Conekta con el Excel de lo que cerraron los agentes (parche 19.2.0). PENDIENTES_CIERRES_CORREOS (separado por comas) lo cambia."""
    if s.get("perfil") not in (Perfil.SUPERVISOR.value, Perfil.DIRECCION.value):
        return False
    lista = {c.strip().lower() for c in (os.environ.get("PENDIENTES_CIERRES_CORREOS") or CIERRES_CORREOS_POR_OMISION).split(",") if c.strip()}
    return _es_jeremy(s) or str(s.get("correo", "")).lower() in lista


def _exigir_direccion(s: dict) -> None:
    if s.get("perfil") != Perfil.DIRECCION.value:
        raise HTTPException(403, "Solo Dirección puede hacer esto.")


def _quien(s: dict) -> str:
    return str(s.get("correo", "")).lower()


RAMSES_EMAIL = "ramses.sanchez@grupocsi.com"
LIDER = "lider"                                                                    # «campaña» de las retros de Team Leaders y Supervisores (Liderazgo y administración)


def _quienes_retros_lider() -> set:
    """Correos que pueden preparar, quitar y restaurar retros de Team Leaders y Supervisores: Ramsés y Jeremy. RETROS_LIDER_QUIENES (correos separados por coma) lo cambia."""
    env = os.environ.get("RETROS_LIDER_QUIENES", "")
    lista = {x.strip().lower() for x in env.split(",") if x.strip()}
    return lista or {JEREMY_EMAIL.lower(), RAMSES_EMAIL}


def _puede_retros_lider(s: dict) -> bool:
    return s.get("perfil") == Perfil.DIRECCION.value and _quien(s) in _quienes_retros_lider()


def _exigir_dueno_retro(retro_id: int, s: dict) -> None:
    """Una retro de Liderazgo solo la cambia quien puede brindarlas (Ramsés o Jeremy)."""
    if store.campana_de_retro(retro_id) == LIDER and not _puede_retros_lider(s):
        raise HTTPException(403, "Solo Ramsés y Jeremy pueden cambiar las retros de Team Leaders y Supervisores.")


def _campana_retros(campana: str, s: dict, escribir: bool = True) -> str:
    """Campaña a la que pertenecen las retros de asistencia: Conekta (la de siempre) o una dada de alta desde el dashboard. En una campaña dada de alta solo
    Dirección y los Supervisores / Team Leaders de esa campaña pueden verlas y guardarlas."""
    campana = (campana or store.CAMPANA).strip() or store.CAMPANA
    if campana == store.CAMPANA:
        return campana
    if campana == LIDER:                                                           # Team Leaders y Supervisores: las ve Dirección; solo Ramsés y Jeremy las brindan
        if s.get("perfil") != Perfil.DIRECCION.value:
            raise HTTPException(403, "Solo Dirección puede ver las retros de Team Leaders y Supervisores.")
        if escribir and not _puede_retros_lider(s):
            raise HTTPException(403, "Solo Ramsés y Jeremy pueden brindar retros a Team Leaders y Supervisores.")
        return campana
    try:
        from app.campanas import store as cstore
        existe = campana in cstore.definidas()
    except Exception:                                                              # noqa: BLE001
        existe = False
    if not existe:
        raise HTTPException(404, "No existe esa campaña.")
    from app.asistencia import permisos
    if not permisos.puede_modificar(campana, s):
        raise HTTPException(403, "Solo Dirección y los supervisores de esa campaña pueden usar sus retros.")
    return campana


# ------------------------------------------------------------------ libro en memoria (cambia solo cuando el cron deja una copia nueva)
_cache: Dict[str, Any] = {"mtime": None, "wb": None}


def _wb():
    import openpyxl
    p = recalculo.copia_excel()
    if not os.path.exists(p):
        raise HTTPException(503, "Todavía no hay copia de la bitácora en el servidor; el proceso de actualización debe correr al menos una vez.")
    m = os.stat(p).st_mtime_ns
    if _cache["mtime"] != m:
        _cache["wb"], _cache["mtime"] = openpyxl.load_workbook(p, data_only=True), m
    return _cache["wb"]


def _contexto() -> validar.Contexto:
    from app.bitacora import fuente
    if fuente.es_base():                                                      # con la base como fuente la revisión no necesita el Excel
        return overlay.contexto(None, hoy=_hoy())
    return overlay.contexto(_wb(), hoy=_hoy())


# ------------------------------------------------------------------ estado
def retros_dict(s: dict) -> Dict[str, Any]:
    """Lo de retros que el navegador necesita; funciona con o sin la base `bitacora`."""
    jer = _es_jeremy(s)
    camp: Dict[str, Any] = {}
    try:                                                                           # retros de asistencia de las campañas dadas de alta desde el dashboard (las que ese usuario puede ver)
        from app.campanas import store as cstore
        for slug in sorted(cstore.definidas()):
            try:
                _campana_retros(slug, s)
            except HTTPException:
                continue
            camp[slug] = {"asistencia": store.retros("asistencia", slug), "descartadas": store.descartadas(slug)}
    except Exception:                                                              # noqa: BLE001
        log.exception("bitacora: no se pudieron leer las retros de las campañas nuevas")
    if s.get("perfil") == Perfil.DIRECCION.value:                                  # Liderazgo y administración: sus retros las ve Dirección
        try:
            camp[LIDER] = {"asistencia": store.retros("asistencia", LIDER), "descartadas": store.descartadas(LIDER)}
        except Exception:                                                          # noqa: BLE001
            log.exception("bitacora: no se pudieron leer las retros de Liderazgo")
    return {"retros_ok": True,
            "retros": {"calidad": store.retros("calidad"), "asistencia": store.retros("asistencia"), "descartadas": store.descartadas()},
            "retros_camp": camp,
            "retro_desde": retro_avisos.desde(),
            "yo": {"correo": _quien(s), "nombre": s.get("nombre"), "perfil": s.get("perfil"), "es_jeremy": jer, "es_direccion": s.get("perfil") == Perfil.DIRECCION.value, "puede_retros_lider": _puede_retros_lider(s), "puede_cierres": _puede_cierres(s)}}


def _reingresos() -> list:
    """No. de empleado de Conekta dados de baja desde Equipo: el cuadro de altas los deja capturar de nuevo con el mismo número."""
    try:
        from app.campanas import conekta
        return sorted(conekta.bajas_vigentes())
    except Exception:                                                              # noqa: BLE001
        return []


def _historial_visible(s: dict) -> List[Dict[str, Any]]:
    """Jeremy: todo el historial. Un Supervisor: solo los lotes de las campañas dadas de alta donde él es supervisor (parche 19.0.6). Los demás: nada."""
    if _es_jeremy(s):
        return [_lote_publico(l) for l in store.lotes(todas=True)]
    if s.get("perfil") != Perfil.SUPERVISOR.value:
        return []
    try:
        from app.asistencia import permisos
        from app.campanas import store as cstore
        propias = {slug for slug in cstore.definidas() if permisos.puede_modificar(slug, s)}
    except Exception:                                                              # noqa: BLE001
        log.exception("bitacora: no se pudo ver de qué campañas es supervisor")
        return []
    return [_lote_publico(l) for l in store.lotes(todas=True) if l.get("campana") in propias]


def estado_dict(s: dict) -> Dict[str, Any]:
    """Todo lo que el navegador necesita para los cuadros de carga, altas, historial y retros. Lo usan GET /estado y la página principal
    (frontend.py lo inyecta en `window.__bitacora`, así no hay una segunda llamada al abrir el dashboard). El historial solo se incluye para Jeremy."""
    from app.routers.dashboard import PERIOD_DATA_PATH
    est = overlay.leer_estado(PERIOD_DATA_PATH)
    prod = est.get("prod") or {"pend": {}, "sin": {}, "res": {}}
    prod["cerradoHasta"] = overlay.cerrado_hasta()
    jer = _es_jeremy(s)
    altas = [{"lote": v["lote_id"], **v["datos"]} for v in sorted(store.vigentes_por_clave("altas").values(), key=lambda v: (v["datos"]["ing"], v["datos"]["emp"]), reverse=True)]
    return {"activo": True, "hoy": _hoy().isoformat(), "cerrados": store.meses_cerrados(), "agentes": est.get("agentes", []),
            "tipificaciones": est.get("tipificaciones", []), "ultimo_dia": est.get("ultimo_dia"), "prod": prod,
            "plantilla_contratada": store.config_vigente("plantilla_contratada"), "altas": altas, "reingresos": _reingresos(),
            "historial": _historial_visible(s),
            **retros_dict(s)}


def para_pagina(s: dict) -> Dict[str, Any]:
    """Como estado_dict, pero nunca rompe la página: sin base o con error devuelve {"activo": False}."""
    try:
        if s.get("perfil") not in (Perfil.SUPERVISOR.value, Perfil.DIRECCION.value):
            return {"activo": False}
        if not db.activo():                                                        # sin base: la lista de agentes (del Excel) y las retros (almacén propio)
            out: Dict[str, Any] = {"activo": False, "agentes": _agentes_excel()}
            try:
                out.update(retros_dict(s))
            except Exception:                                                      # noqa: BLE001
                log.exception("bitacora: no se pudieron leer las retros (almacén de retros)")
            return out
        return estado_dict(s)
    except Exception:                                                              # noqa: BLE001
        log.exception("bitacora: no se pudo armar el estado para la página")
        return {"activo": False}


# ------------------------------------------------------------------ lista de agentes cuando todavía no hay base (solo lectura, directo de la copia del Excel)
_cache_ag: Dict[str, Any] = {"mtime": None, "lista": []}


def _agentes_excel() -> List[Dict[str, Any]]:
    """[{emp, n, t, baja}] de la hoja Agentes de la copia de la bitácora. Nunca lanza (sin copia o con error devuelve [])."""
    try:
        import openpyxl
        p = recalculo.copia_excel()
        if not os.path.exists(p):
            return []
        m = os.stat(p).st_mtime_ns
        if _cache_ag["mtime"] == m:
            return _cache_ag["lista"]
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        try:
            if "Agentes" not in wb.sheetnames:
                return []
            filas = wb["Agentes"].iter_rows(values_only=True)
            head = next(filas, None) or ()
            ix = {str(h).strip(): i for i, h in enumerate(head) if h is not None}
            if "No. de Empleado" not in ix or "Nombre del Agente" not in ix:
                return []
            out, vistos = [], set()
            for r in filas:
                num, nom = overlay._num(r[ix["No. de Empleado"]]), r[ix["Nombre del Agente"]]
                if not num or not nom or num in vistos:
                    continue
                vistos.add(num)
                tipo = r[ix["Tipo de Agente"]] if "Tipo de Agente" in ix else None
                baja = overlay._d(r[ix["Fecha de Baja"]]) if "Fecha de Baja" in ix and r[ix["Fecha de Baja"]] is not None else None
                out.append({"emp": num, "n": str(nom).strip(), "t": str(tipo).strip() if tipo else "", "baja": baja.isoformat() if baja else None})
        finally:
            wb.close()
        out.sort(key=lambda a: a["n"])
        _cache_ag.update(mtime=m, lista=out)
        return out
    except Exception:                                                              # noqa: BLE001
        log.exception("bitacora: no se pudo leer la lista de agentes del Excel")
        return []


@router.get("/estado")
def estado(request: Request):
    return estado_dict(_sesion(request))


class Carga(BaseModel):
    modulo: str
    filas: List[Dict[str, Any]] = Field(default_factory=list)
    archivo: str = "captura"
    detalle: Optional[str] = None
    dup: str = "omitir"       # omitir | actualizar | detener
    err: str = "buenas"       # buenas | nada


def _validar(c: Carga, ctx: validar.Contexto):
    if c.modulo not in MODULOS:
        raise HTTPException(400, f"Módulo desconocido: {c.modulo}")
    if len(c.filas) > MAX_FILAS:
        raise HTTPException(413, f"Máximo {MAX_FILAS} filas por carga.")
    if c.modulo == "kpis":
        return validar.validar_kpis(c.filas, ctx)
    if c.modulo == "tickets":
        if os.environ.get("BITACORA_TICKETS_DE_LA_BITACORA", "1") != "0":                    # parche 19.0.5
            raise HTTPException(410, "Los tickets de Conekta salen de la bitácora (Tickets Diarios); ya no se cargan al dashboard.")
        return validar.validar_tickets(c.filas, ctx)
    if c.modulo in ("calex", "caltc"):
        return validar.validar_calidad(c.filas, c.modulo, ctx)
    return validar.validar_altas(c.filas, ctx)


def _resumen(res: List[Dict[str, Any]], con: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [{"n": r["n"], "st": r["st"], "er": r["er"], "av": r["av"], "previo": r.get("previo")} for r in res]


MAX_XLSX = 8 * 1024 * 1024
MAX_FILAS_XLSX = 50_000


def _celda(v) -> str:
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if (v.hour, v.minute, v.second) == (0, 0, 0) else v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.time):
        return v.strftime("%H:%M")
    if isinstance(v, bool):
        return "Sí" if v else "No"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


@router.post("/cargas/leer")
async def leer_xlsx(request: Request, archivo: UploadFile = File(...)):
    """Lee un .xlsx de la plantilla y devuelve cada hoja como matriz de texto. Se hace en el servidor (openpyxl) para que el navegador no dependa de
    ninguna librería externa; las reglas y la validación de la carga siguen siendo las de /cargas/revisar y /cargas/confirmar."""
    _sesion(request)
    datos = await archivo.read(MAX_XLSX + 1)
    if len(datos) > MAX_XLSX:
        raise HTTPException(413, "El archivo pesa más de 8 MB.")
    import io

    import openpyxl

    def _leer():
        wb = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
        out = {}
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                continue
            filas = []
            for i, r in enumerate(ws.iter_rows(values_only=True)):
                if i > MAX_FILAS_XLSX:
                    raise ValueError("demasiadas filas")
                celdas = [_celda(c) for c in r]
                while celdas and celdas[-1] == "":
                    celdas.pop()
                if celdas:
                    filas.append(celdas)
            out[ws.title] = filas
        return out
    try:
        hojas = await asyncio.to_thread(_leer)
    except Exception:                                                              # noqa: BLE001
        raise HTTPException(400, "No pude leer ese archivo como Excel (.xlsx).")
    return {"hojas": hojas}


@router.post("/cargas/revisar")
def revisar(c: Carga, request: Request):
    _sesion(request)
    ctx = _contexto()
    res = _validar(c, ctx)
    con = validar.conteo(res, c.dup, c.err)
    return {"conteo": con, "filas": _resumen(res, con)}


@router.post("/cargas/confirmar")
def confirmar(c: Carga, request: Request):
    s = _sesion(request)
    if c.modulo == "altas" and not _es_jeremy(s):
        raise HTTPException(403, "Las altas de personal las confirma solo el Head de Q.A.")
    ctx = _contexto()
    res = _validar(c, ctx)
    con = validar.conteo(res, c.dup, c.err)
    if con["bloq"]:
        raise HTTPException(409, detail={"mensaje": con["bloq"], "conteo": con})
    elegidas = [r for r in res if r["datos"] is not None and (r["st"] in ("ok", "aviso") or (r["st"] == "existe" and c.dup == "actualizar"))]
    # misma llave dos veces en el archivo: queda la última
    por_clave: Dict[str, Dict[str, Any]] = {}
    for r in elegidas:
        por_clave[str(r["clave"])] = r
    filas = [{"clave": k, "datos": r["datos"]} for k, r in por_clave.items()]
    if not filas:
        raise HTTPException(409, detail={"mensaje": "No hay filas para cargar.", "conteo": con})
    fechas = Counter((f["datos"].get("fecha") or f["datos"].get("ing") or "")[:7] for f in filas)
    mes = fechas.most_common(1)[0][0] or _hoy().isoformat()[:7]
    resumen = {"cargadas": len(filas), "omitidas": con["existe"] + (con["all"] - con["ok"] - con["aviso"] - con["existe"] - con["error"]) if c.dup != "actualizar" else 0,
               "avisos": con["aviso"], "errores": con["error"], "actualizadas": con["existe"] if c.dup == "actualizar" else 0}
    lote_id = store.crear_lote(_LOTE_MODULO[c.modulo], c.archivo[:200], mes, _quien(s), str(s.get("nombre") or ""), filas, resumen, detalle=c.detalle)
    aviso = None
    try:
        recalculo.recalcular()
    except Exception as e:                                                          # la carga ya quedó guardada; los números se actualizan en la siguiente corrida
        log.exception("recalcular tras la carga %s", lote_id)
        aviso = "La carga se guardó, pero no se pudieron recalcular los números ahora; se verán en la próxima actualización."
    return {"lote": lote_id, "cargadas": len(filas), "resumen": resumen, "conteo": con, "aviso": aviso}


# ------------------------------------------------------------------ historial y deshacer
def _lote_publico(l: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": l["id"], "campana": l.get("campana"), "modulo": l["modulo"], "archivo": l["archivo"], "detalle": l["detalle"], "mes": l["mes"], "por": l["autor"], "por_nombre": l["autor_nombre"],
            "ts": l["creado_en"], "estado": l["estado"], "revertido_por": l["revertido_por"], "revertido_en": l["revertido_en"], "nota": l["nota"], "resumen": l["resumen"]}


@router.get("/historial")
def historial(request: Request):
    s = _sesion(request)
    if not _es_jeremy(s) and s.get("perfil") != Perfil.SUPERVISOR.value:
        raise HTTPException(403, "El historial de cargas es solo para el Head de Q.A. y los supervisores de cada campaña.")
    return {"lotes": _historial_visible(s)}


@router.post("/lotes/{lote_id}/deshacer")
def deshacer(lote_id: int, request: Request):
    s = _sesion(request)
    l = store.lote(lote_id)
    if not l:
        raise HTTPException(404, "No existe esa carga.")
    if not _es_jeremy(s) and l["autor"] != _quien(s):
        raise HTTPException(403, "Solo puedes deshacer tus propias cargas.")
    if l["modulo"] in ("campana", "personal", "baja", "permiso"):                   # altas de campañas, personal, bajas y permisos: no dependen del cierre de mes
        from app.campanas import store as cs
        if not cs.puede_crear(_quien(s)):
            raise HTTPException(403, "Solo Jeremy o Ramsés pueden deshacer el alta de una campaña, de su personal o una baja.")
        if l["estado"] != "aplicado":
            raise HTTPException(409, "Esa carga ya estaba deshecha.")
        alta_completa = l["modulo"] == "campana" and cs.lote_alta(l["campana"]) == lote_id        # los demás lotes «campana» son cambios de configuración
        if alta_completa:
            pass                                                                    # parche 18.15: la campaña se puede eliminar aunque ya tenga movimientos; no se borra nada (ver campanas/store.uso)
        elif l["modulo"] == "personal":
            rs = l.get("resumen") or {}
            if rs.get("lado") == "origen" and rs.get("par"):                         # cambio de campaña: al deshacerlo la persona sale de la campaña de destino
                vacia = cs.sin_responsable(rs.get("hacia") or "", sin_lote=int(rs["par"]))
            else:
                vacia = cs.sin_responsable(l["campana"], sin_lote=lote_id)
            if vacia:
                raise HTTPException(409, "No se puede deshacer: la campaña se quedaría sin ningún Agente ni Supervisor.")
        n = cs.deshacer(l["campana"], _quien(s), solo_lote=None if alta_completa else lote_id)
        return {"ok": True, "aviso": None, "lotes": n}
    from app.bitacora import admin as _admin
    if l["modulo"] in _admin.MODULOS and not _admin_captura.puede_capturar(s):
        raise HTTPException(403, "Solo Ramsés y Jeremy pueden deshacer la captura de Facturación, Licencias, Otros Costos y Contrato.")
    from app.bitacora import fuente as _fu, migrar as _mg
    de_migracion = l["modulo"] in (_fu.MOD_AGENTES, _fu.MOD_TIPIFS) or l.get("archivo") == _mg.ARCHIVO
    if de_migracion and _fu.es_base():
        raise HTTPException(409, "Los datos ya salen de la base: regresa la fuente a «Excel de la bitácora» antes de deshacer la migración.")
    if l["mes"] and not de_migracion and l["modulo"] not in ("altas", "cedit", "cbaja") and l["modulo"] not in _admin.MODULOS and store.mes_cerrado(l["mes"]):
        raise HTTPException(409, f"El mes {l['mes']} está cerrado; pide a Dirección que lo reabra.")
    if not store.revertir(lote_id, _quien(s), nota="Revertida por " + ("Head de Q.A." if _es_jeremy(s) else "quien la cargó")):
        raise HTTPException(409, "Esa carga ya estaba deshecha.")
    if l["modulo"] in ("altas", "cedit", "cbaja"):                                  # el equipo de Conekta cambia al momento (edición, baja o alta deshechas)
        from app.campanas import conekta
        conekta.invalidar()
    aviso = None
    try:
        recalculo.recalcular()
    except Exception:
        log.exception("recalcular tras deshacer %s", lote_id)
        aviso = "Se deshizo la carga, pero los números se actualizarán en la próxima corrida."
    return {"ok": True, "aviso": aviso}


# ------------------------------------------------------------------ migración de la bitácora de Excel a la base (parche 18.19)
class FuenteIn(BaseModel):
    fuente: str


def _exigir_migrador(request: Request) -> dict:
    s = _sesion(request)
    if not _es_jeremy(s):
        raise HTTPException(403, "La migración de la bitácora la maneja solo el Head de Q.A.")
    return s


def _estado_migracion() -> Dict[str, Any]:
    from app.bitacora import fuente, migrar
    cap = overlay.capa()
    return {"fuente": fuente.fuente(), "historial_fuente": fuente.historial_fuente()[:10], "copia": recalculo.hay_copia(), "vista": migrar.leer_vista(),
            "en_base": {"kpis": len(cap.get("kpis", {})), "tickets": len(cap.get("tickets", {})), "calidad": len(cap.get("calidad", {})),
                        "agentes": len(fuente.catalogo_agentes()), "tipificaciones": len(fuente.catalogo_tipificaciones())}}


@router.get("/migracion")
def migracion(request: Request):
    _exigir_migrador(request)
    return _estado_migracion()


@router.post("/migracion/revisar", status_code=202)
def migracion_revisar(request: Request):
    """Lee la copia de la bitácora, cuenta lo que se migraría y compara los números del dash con el Excel contra los que saldrían de la base. Corre en segundo plano."""
    s = _exigir_migrador(request)
    from app.bitacora import migrar
    if not recalculo.hay_copia():
        raise HTTPException(503, "Todavía no hay copia de la bitácora en el servidor; el proceso de actualización debe correr al menos una vez.")
    if not migrar.revisar_en_segundo_plano(recalculo.copia_excel(), _quien(s)):
        raise HTTPException(409, "Ya hay una revisión en curso.")
    return {"ok": True}


@router.post("/migracion/ejecutar")
def migracion_ejecutar(request: Request):
    """Copia a la base lo que falta del Excel (solo agrega; nunca pisa lo ya cargado desde el dash). No cambia la fuente."""
    s = _exigir_migrador(request)
    from app.bitacora import migrar
    v = migrar.leer_vista()
    if v.get("estado") != "listo":
        raise HTTPException(409, "Primero revisa la migración (botón «Revisar»).")
    if not recalculo.hay_copia():
        raise HTTPException(503, "Todavía no hay copia de la bitácora en el servidor.")
    import openpyxl
    wb = openpyxl.load_workbook(recalculo.copia_excel(), data_only=True)
    r = migrar.ejecutar(wb, _quien(s), str(s.get("nombre") or ""), hoy=_hoy())
    aviso = None
    try:
        recalculo.recalcular()
    except Exception:                                                              # noqa: BLE001
        log.exception("recalcular tras la migración")
        aviso = "La migración se guardó, pero no se pudieron recalcular los números ahora; se verán en la próxima actualización."
    return {"ok": True, "aviso": aviso, **r}


@router.post("/migracion/fuente")
def migracion_fuente(b: FuenteIn, request: Request):
    """Cambia de dónde salen los datos operativos: «base» (lo guardado aquí) o «excel» (como antes). Se puede regresar en cualquier momento."""
    s = _exigir_migrador(request)
    from app.bitacora import fuente
    if b.fuente not in ("base", "excel"):
        raise HTTPException(400, "La fuente debe ser «base» o «excel».")
    if b.fuente == "base":
        e = _estado_migracion()["en_base"]
        if not (e["agentes"] and e["tickets"] and e["kpis"]):
            raise HTTPException(409, "La base todavía no tiene los catálogos, los KPIs y los tickets: primero migra la bitácora.")
    if fuente.fuente() == b.fuente:
        return {"ok": True, "fuente": b.fuente, "aviso": None}
    fuente.poner_fuente(b.fuente, _quien(s))
    aviso = None
    try:
        recalculo.recalcular()
    except Exception:                                                              # noqa: BLE001
        log.exception("recalcular tras cambiar la fuente")
        aviso = "La fuente cambió, pero no se pudieron recalcular los números ahora; se verán en la próxima actualización."
    log.info("fuente de datos de la bitácora: %s (por %s)", b.fuente, _quien(s))
    return {"ok": True, "fuente": b.fuente, "aviso": aviso}


# ------------------------------------------------------------------ altas
@router.get("/altas")
def altas(request: Request):
    _sesion(request)
    cap = store.vigentes_por_clave("altas")
    return {"altas": [{"lote": v["lote_id"], **v["datos"]} for v in sorted(cap.values(), key=lambda v: (v["datos"]["ing"], v["datos"]["emp"]), reverse=True)]}


# ------------------------------------------------------------------ cierre de mes
class Mes(BaseModel):
    mes: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


@router.get("/cierres")
def cierres(request: Request):
    _sesion(request)
    return {"cerrados": store.meses_cerrados(), "cerrado_hasta": overlay.cerrado_hasta()}


@router.post("/cierres")
def cerrar(m: Mes, request: Request):
    s = _sesion(request)
    _exigir_direccion(s)
    from app.routers.dashboard import PERIOD_DATA_PATH
    sin = [f for f, v in (((overlay.leer_estado(PERIOD_DATA_PATH).get("prod") or {}).get("sin")) or {}).items() if str(v[1])[:7] == m.mes]
    if sin:
        raise HTTPException(409, f"El mes tiene {len(sin)} ticket(s) sin estatus; corrígelos y vuelve a intentar el cierre.")
    store.cerrar_mes(m.mes, _quien(s))
    return {"cerrados": store.meses_cerrados()}


@router.delete("/cierres/{mes}")
def reabrir(mes: str, request: Request):
    s = _sesion(request)
    _exigir_direccion(s)
    if not store.reabrir_mes(mes, _quien(s)):
        raise HTTPException(404, "Ese mes no estaba cerrado desde el dashboard (los de la línea base se reabren quitando BITACORA_CERRADO_HASTA_MES).")
    return {"cerrados": store.meses_cerrados()}


# ------------------------------------------------------------------ plantilla contratada
class Plantilla(BaseModel):
    valor: int = Field(ge=0, le=999)
    vigente_desde: Optional[dt.date] = None


@router.get("/plantilla")
def plantilla(request: Request):
    s = _sesion(request)
    _exigir_direccion(s)
    return {"valor": store.config_vigente("plantilla_contratada"), "historial": store.config_historial("plantilla_contratada")}


@router.post("/plantilla")
def poner_plantilla(p: Plantilla, request: Request):
    s = _sesion(request)
    _exigir_direccion(s)
    store.poner_config("plantilla_contratada", p.valor, _quien(s), p.vigente_desde)
    return {"valor": store.config_vigente("plantilla_contratada")}


# ------------------------------------------------------------------ retros (minuta de calidad y retros de asistencia)
MAX_DATOS_RETRO = 40_000


class RetroIn(BaseModel):
    tipo: str = Field(pattern=r"^(calidad|asistencia)$")
    no_empleado: int = Field(ge=1, le=99999999)
    fecha: dt.date                                   # fecha del evento (evaluación de calidad, falta, retardo) o de la reunión
    datos: Dict[str, Any]                            # lo que el cuadro de la minuta guarda: clave del evento, horas, comentarios, texto de la minuta…
    campana: str = ""                                # vacío = Conekta; o el slug de una campaña dada de alta desde el dashboard (solo retros de asistencia)


@router.get("/cierres-agentes.xlsx")
def cierres_de_agentes(request: Request, desde: Optional[str] = None, hasta: Optional[str] = None):
    """Excel en tiempo real de los pendientes que los agentes marcaron (cerrado, en espera, escalado), con si la bitácora ya trae el cierre. Parche 19.2.0."""
    from fastapi.responses import Response
    s = request.session
    if "correo" not in s:
        raise HTTPException(401, "Sin sesión iniciada.")
    if not _puede_cierres(s):
        raise HTTPException(403, "No tienes acceso a este archivo.")
    for f in (desde, hasta):
        if f:
            try:
                dt.date.fromisoformat(f)
            except ValueError:
                raise HTTPException(422, "Las fechas van como AAAA-MM-DD.")
    from app.auxiliares import pendientes as pend
    log.info("Descarga de cierres de agentes: %s", s.get("correo"))
    nombre = "Cierres_de_agentes_%s.xlsx" % dt.datetime.now(ZoneInfo("America/Mexico_City")).strftime("%Y-%m-%d_%H%M")
    return Response(content=pend.descarga_xlsx(desde, hasta), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % nombre, "Cache-Control": "no-store"})


@router.get("/retros")
def lista_retros(request: Request, tipo: str, no_empleado: Optional[int] = None, desde: Optional[dt.date] = None, hasta: Optional[dt.date] = None, campana: str = ""):
    s = _sesion_retros(request)
    if tipo not in ("calidad", "asistencia"):
        raise HTTPException(400, "tipo: calidad o asistencia")
    camp = _campana_retros(campana, s, escribir=False)
    if camp != store.CAMPANA and tipo != "asistencia":
        raise HTTPException(400, "En las campañas nuevas solo hay retros de asistencia.")
    return {"retros": store.retros(tipo, camp, no_empleado=no_empleado, desde=desde, hasta=hasta)}


@router.post("/retros")
def crear_retro(r: RetroIn, request: Request):
    s = _sesion_retros(request)
    camp = _campana_retros(r.campana, s)
    if camp != store.CAMPANA and r.tipo != "asistencia":
        raise HTTPException(400, "En las campañas nuevas solo hay retros de asistencia.")
    if len(json.dumps(r.datos, ensure_ascii=False)) > MAX_DATOS_RETRO:
        raise HTTPException(413, "La retro es demasiado grande.")
    clave = r.datos.get("clave")
    if clave:                                        # un mismo evento (p. ej. la falta del 3-nov) no genera dos retros guardadas
        for x in store.retros(r.tipo, camp, no_empleado=r.no_empleado):
            if x["datos"].get("clave") == clave:
                raise HTTPException(409, "Ese evento ya tiene una retro guardada.")
    datos = dict(r.datos, firmante=_quien(s), firmante_nombre=str(s.get("nombre") or ""))
    nuevo = store.crear_retro(r.tipo, r.no_empleado, r.fecha, datos, _quien(s), camp)
    if r.tipo == "calidad":
        recalculo.recalcular_en_segundo_plano()                                    # parche 18.20: la evaluación individual cuenta en el % de calidad
    return {"id": nuevo}


class RetroPut(BaseModel):
    datos: Dict[str, Any]


@router.put("/retros/{retro_id}")
def editar_retro(retro_id: int, r: RetroPut, request: Request):
    s = _sesion_retros(request)
    _exigir_dueno_retro(retro_id, s)
    if len(json.dumps(r.datos, ensure_ascii=False)) > MAX_DATOS_RETRO:
        raise HTTPException(413, "La retro es demasiado grande.")
    datos = dict(r.datos, firmante=_quien(s), firmante_nombre=str(s.get("nombre") or ""))
    if not store.actualizar_retro(retro_id, datos, _quien(s)):
        raise HTTPException(404, "No existe o ya fue anulada.")
    if store.tipo_de_retro(retro_id) == "calidad":
        recalculo.recalcular_en_segundo_plano()
    return {"id": retro_id}


@router.post("/retros/{retro_id}/anular")
def anular_retro(retro_id: int, request: Request):
    s = _sesion_retros(request)
    if not _es_jeremy(s):
        raise HTTPException(403, "Solo el Head de Q.A. puede anular una retro guardada.")
    tipo = store.tipo_de_retro(retro_id)
    if not store.anular_retro(retro_id, _quien(s)):
        raise HTTPException(404, "No existe o ya estaba anulada.")
    if tipo == "calidad":
        recalculo.recalcular_en_segundo_plano()
    return {"ok": True}


# ------------------------------------------------------------------ retros de asistencia: quitar con la «x», restaurar y vigilar los pendientes (aviso a las 48 h)
_CLAVE_RE = r"^[FR]\|[^|]{1,80}\|\d{4}-\d{2}(-\d{2})?(\|\d)?$"


class DescartarIn(BaseModel):
    no_empleado: int = Field(ge=1, le=99999999)
    fecha: dt.date                                                  # fecha del evento (la falta, o el retardo que completó el 2.º/3.º)
    clave: str = Field(pattern=_CLAVE_RE)
    tipo: str = Field(pattern=r"^(faltas|retardos)$")
    nombre: str = Field(min_length=1, max_length=120)
    texto: str = Field(default="", max_length=400)
    campana: str = ""


def _avisar_quitada(d: Dict[str, Any], quien: str, nombre: str, perfil: str) -> None:
    from app.notify import retros as nr
    nr.notificar_quitada(d, quien, nombre, perfil)


@router.post("/retros/descartar")
def descartar_retro(r: DescartarIn, request: Request, bg: BackgroundTasks):
    """Supervisor y Dirección pueden quitar una retro pendiente. Queda guardada como 'descartada' (quién y cuándo) y no vuelve a generarse.
    Si la quita un Supervisor se manda correo a ASISTENCIA_NOTIFY_TO (Ramsés y Jeremy); si la quita Dirección, no."""
    s = _sesion_retros(request)
    camp = _campana_retros(r.campana, s)
    if store.clave_resuelta(r.clave, camp):
        raise HTTPException(409, "Esa retro ya tiene minuta guardada o ya fue quitada.")
    datos = {"clave": r.clave, "key": r.clave, "tipo": r.tipo, "nombre": r.nombre, "texto": r.texto, "fecha": r.fecha.isoformat(),
             "quito": _quien(s), "quito_nombre": str(s.get("nombre") or ""), "quito_perfil": s.get("perfil")}
    if camp != store.CAMPANA:
        datos["campana"] = camp
    rid = store.descartar_retro(r.no_empleado, r.fecha, datos, _quien(s), camp)
    avisa = s.get("perfil") == Perfil.SUPERVISOR.value
    if avisa:
        bg.add_task(_avisar_quitada, datos, _quien(s), str(s.get("nombre") or ""), str(s.get("perfil")))
    return {"id": rid, "aviso": avisa}


@router.post("/retros/{retro_id}/restaurar")
def restaurar_retro(retro_id: int, request: Request):
    s = _sesion_retros(request)
    _exigir_direccion(s)
    _exigir_dueno_retro(retro_id, s)
    if not store.restaurar_retro(retro_id, _quien(s)):
        raise HTTPException(404, "No existe o ya no está quitada.")
    return {"ok": True}


class PendItem(BaseModel):
    key: str = Field(pattern=_CLAVE_RE)
    no_empleado: int = Field(ge=1, le=99999999)
    nombre: str = Field(min_length=1, max_length=120)
    tipo: str = Field(pattern=r"^(faltas|retardos)$")
    fecha: dt.date
    texto: str = Field(default="", max_length=400)


class PendIn(BaseModel):
    completo: bool = False                                          # true cuando la cuadrícula de Asistencia ya cargó: lo que falte en la lista se cierra
    items: List[PendItem] = Field(default_factory=list, max_length=500)
    campana: str = ""                                               # vacío = Conekta


def _revisar_avisos() -> None:
    retro_avisos.revisar()


@router.post("/retros/pendientes")
def reportar_pendientes(p: PendIn, request: Request, bg: BackgroundTasks):
    """El navegador reporta los pendientes que está viendo (los calcula con la cuadrícula). Se vigilan para el aviso de las 48 horas."""
    s = _sesion_retros(request)
    camp = _campana_retros(p.campana, s)
    r = retro_avisos.reportar([i.model_dump() for i in p.items], p.completo, campana=camp)
    bg.add_task(_revisar_avisos)
    return r


# ------------------------------------------------------------------ captura administrativa en el dash (parche 18.21): Facturación, Licencias y Equipo, Otros Costos, Contrato
from app.routers import admin_captura as _admin_captura  # noqa: E402  (al final: usa las funciones de este archivo)
router.include_router(_admin_captura.router)
