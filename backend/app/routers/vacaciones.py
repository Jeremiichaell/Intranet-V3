"""
Vacaciones y récord de asistencia del agente (parche 18.24).

  Agente (sesión local, perfil «Agente»; misma cuenta y vigencia que Auxiliares):
    GET  /api/agente/registro?mes=AAAA-MM     su récord del mes: totales y día por día (asistencias, retardos, faltas, vacaciones, descansos)
    GET  /api/agente/vacaciones               sus solicitudes y la primera fecha que puede elegir
    POST /api/agente/vacaciones               {desde, hasta}   solicita (queda pendiente de autorización del supervisor)
    POST /api/agente/vacaciones/{id}/cancelar retira una solicitud pendiente
  Supervisor de la campaña / Dirección:
    GET  /api/vacaciones/avisos               pendientes (y, para Dirección, resueltas hace poco) de las campañas que puede ver: alimenta la bandeja y la campana
    GET  /api/vacaciones/{campana}/{id}/previa   lo que el supervisor revisa antes de decidir: récord del agente, los días pedidos y quién más pide o ya tiene vacaciones esas fechas
    POST /api/vacaciones/{campana}/{id}/autorizar
    POST /api/vacaciones/{campana}/{id}/rechazar   {motivo}
  Correcciones de incidencias (19.0.3; el agente pide que le revisen un día de su récord):
    GET/POST /api/agente/correcciones   {fecha, pedido, motivo}      POST /api/agente/correcciones/{id}/cancelar
    POST /api/correcciones/{campana}/{id}/resolver   {codigo?, nota?}  sin código = aprobar lo que pidió; con código = corregir          POST .../rechazar {motivo}

Cada paso manda correo a Ramsés y a Jeremy (app/notify/vacaciones.py). El agente nunca recibe el número de empleado de nadie ni datos de otras personas.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field

from app.access.profiles import Perfil
from app.asistencia import correcciones, parser, permisos, registro, saldos, store, vacaciones
from app.auxiliares import roster
from app.guardias import agentes
from app.notify import correcciones as ncor
from app.notify import vacaciones as nvac
from app.routers.dashboard import _require_session

log = logging.getLogger("vacaciones")
router = APIRouter(tags=["vacaciones"])


# ---------------------------------------------------------------- agente
def _agente(request: Request) -> Dict[str, Any]:
    from app.routers import auxiliares as ax                                  # import tardío: ese módulo importa a medio dash
    c = ax._agente_vigente(request)
    camp = ax._camp_de(c["num"])
    nombre = (roster.plantilla(camp).get(c["num"]) or {}).get("nombre") or (agentes.buscar(c["num"]) or {}).get("nombre") or c.get("nombre") or ""
    return {"num": str(c["num"]), "camp": camp, "nombre": nombre}


@router.get("/api/agente/registro")
def mi_registro(request: Request, mes: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$")):
    a = _agente(request)
    hoy = vacaciones.hoy_local()
    try:
        from app.notify import asistencia as nasis
        r = registro.mes(a["camp"], a["num"], a["nombre"], mes or hoy.isoformat()[:7], hoy=hoy)
        r["campana_nombre"] = nasis._camp_nombre(a["camp"])                  # para que el encabezado diga «Getnet Onboarding» y no el identificador de la campaña
        r["vac_saldo"] = _saldo_de(a)                                         # 18.28: días de vacaciones que le quedan (None si no está en el archivo de Recursos Humanos)
        return r
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _saldo_de(a: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        return saldos.saldo(a["camp"], a["num"], a["nombre"])
    except Exception:                                                        # noqa: BLE001  (sin saldo antes que sin récord)
        log.exception("vacaciones %s: saldo de %s", a["camp"], a["num"])
        return None


def _mias(a: Dict[str, Any]) -> Dict[str, Any]:
    p = vacaciones.primera_fecha()
    return {"saldo": _saldo_de(a), "solicitudes": vacaciones.de_agente(a["camp"], a["num"]), "primera_fecha": p.isoformat(), "primera_texto": vacaciones.fmt(p),
            "anticipacion": store.VAC_ANTICIPACION_DIAS, "max_dias": vacaciones.MAX_DIAS}


@router.get("/api/agente/vacaciones")
def mis_vacaciones(request: Request):
    return _mias(_agente(request))


class SolicitudIn(BaseModel):
    desde: str = Field(min_length=10, max_length=10)
    hasta: Optional[str] = Field(default=None, min_length=10, max_length=10)


@router.post("/api/agente/vacaciones")
async def solicitar(body: SolicitudIn, request: Request, background: BackgroundTasks):
    a = _agente(request)
    try:
        it = await asyncio.to_thread(vacaciones.solicitar, a["camp"], a["num"], a["nombre"], body.desde, body.hasta or body.desde)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log.info("vacaciones %s: solicitud %s de %s (%s a %s)", a["camp"], it["id"], a["nombre"], it["desde"], it["hasta"])
    background.add_task(nvac.notify, "solicitada", it, a["nombre"])
    return _mias(a)


@router.post("/api/agente/vacaciones/{id_}/cancelar")
async def cancelar(id_: str, request: Request):
    a = _agente(request)
    try:
        await asyncio.to_thread(vacaciones.cancelar, a["camp"], id_, a["num"])
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return _mias(a)


# ---------------------------------------------------------------- supervisor / Dirección
def _perfil(session: dict) -> Perfil:
    try:
        return Perfil(session["perfil"])
    except Exception:
        raise HTTPException(status_code=403, detail="Perfil de sesión inválido.")


def _quien(session: dict) -> str:
    nombre = session.get("nombre")
    return (f"{nombre} · " if nombre else "") + (session.get("correo") or "desconocido")


def _campanas_visibles(session: dict) -> List[str]:
    from app.routers import asistencia as ra
    todas = sorted(c for c in ra._campanas() if c != "lider")
    if _perfil(session) == Perfil.DIRECCION:
        return todas
    return [c for c in todas if permisos.puede_modificar(c, session)]


@router.get("/api/vacaciones/avisos")
def avisos(request: Request):
    s = _require_session(request)
    if _perfil(s) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no tiene solicitudes de vacaciones.")
    from app.notify import asistencia as nasis
    dir_ = _perfil(s) == Perfil.DIRECCION
    out = []
    for camp in _campanas_visibles(s) + (["lider"] if dir_ else []):                                      # 19.0.5: Dirección responde también las correcciones que piden los supervisores (Liderazgo)
        pend = [vacaciones._publico(x) for x in vacaciones.pendientes(camp)] if camp != "lider" else []
        for x, y in zip(pend, vacaciones.pendientes(camp) if camp != "lider" else []):                  # 18.28: cuántos días le quedan a quien pide (el supervisor decide con eso a la vista)
            sd = saldos.saldo(camp, y["num"], y["nombre"])
            x["saldo"] = {"disponibles": sd["disponibles"], "pide": saldos.habiles(y["desde"], y["hasta"]), "total": sd["total"]} if sd else None
        rec = [vacaciones._publico(x) for x in vacaciones.recientes(camp)] if dir_ and camp != "lider" else []
        cpend = [correcciones._publico(x) for x in correcciones.pendientes(camp)]                         # 19.0.3: revisiones de incidencias que piden los agentes
        crec = [correcciones._publico(x) for x in correcciones.recientes(camp)] if dir_ else []
        if pend or rec or cpend or crec:
            out.append({"campana": camp, "nombre": nasis._camp_nombre(camp), "pendientes": pend, "recientes": rec, "correcciones": {"pendientes": cpend, "recientes": crec}})
    return {"campanas": out, "es_direccion": dir_, "total_pendientes": sum(len(c["pendientes"]) + len(c["correcciones"]["pendientes"]) for c in out)}


def _resolver(camp: str, session: dict) -> None:
    if camp == "lider" and _perfil(session) == Perfil.DIRECCION:                                          # 19.0.5: las correcciones de los supervisores las resuelve Dirección
        return
    if camp == "lider" or camp not in {c for c in _campanas_visibles(session)}:
        raise HTTPException(status_code=403, detail="Solo el supervisor de esta campaña (o Dirección) puede resolver sus solicitudes.")


@router.get("/api/vacaciones/{camp}/{id_}/previa")
def previa(camp: str, id_: str, request: Request):
    """Previsualizar antes de autorizar. Misma regla que autorizar: solo el supervisor registrado de ESA campaña o Dirección (otro supervisor, o uno sin campaña, recibe 403)."""
    s = _require_session(request)
    if _perfil(s) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no tiene solicitudes de vacaciones.")
    _resolver(camp, s)
    todas = vacaciones.listar(camp)
    it = next((x for x in todas if x["id"] == id_), None)
    if it is None:
        raise HTTPException(status_code=404, detail="No encontré esa solicitud.")
    hoy = vacaciones.hoy_local()
    out: Dict[str, Any] = {"id": it["id"], "nombre": it["nombre"], "desde": it["desde"], "hasta": it["hasta"], "dias": it["dias"], "estado": it["estado"], "creada": it["creada"]}
    try:
        cods = registro.codigos(camp, it["num"], it["nombre"], it["desde"], it["hasta"], hoy=hoy)
        d0, d1 = dt.date.fromisoformat(it["desde"]), dt.date.fromisoformat(it["hasta"])
        rango = []
        for k in range((d1 - d0).days + 1):
            d = d0 + dt.timedelta(days=k)
            c = (cods.get(d.isoformat()) or {}).get("c")
            rango.append({"fecha": d.isoformat(), "dia": registro.DIAS[d.weekday()], "codigo": c, "texto": registro.TEXTO.get(c, c) if c else None})
        out["rango"] = rango
        m = registro.mes(camp, it["num"], it["nombre"], hoy.isoformat()[:7], hoy=hoy)
        out["mes"] = {"titulo": m["titulo"], "totales": m["totales"]}
    except Exception:                                                      # noqa: BLE001  (la previa se muestra sin el récord antes que no mostrarse)
        log.exception("vacaciones %s: previa sin récord de %s", camp, id_)
    try:
        sd = saldos.saldo(camp, it["num"], it["nombre"])
        if sd:
            sd["pide"] = saldos.habiles(it["desde"], it["hasta"])
        out["saldo"] = sd
    except Exception:                                                      # noqa: BLE001
        log.exception("vacaciones %s: previa sin saldo de %s", camp, id_)
    out["traslapes"] = [{"nombre": x["nombre"], "desde": x["desde"], "hasta": x["hasta"], "estado": x["estado"]}
                        for x in todas if x["id"] != id_ and x["num"] != it["num"] and x["estado"] in ("pendiente", "autorizada")
                        and vacaciones._se_cruzan(it["desde"], it["hasta"], x["desde"], x["hasta"]) and x["hasta"] >= hoy.isoformat()]
    try:
        out["plantilla"] = len(roster.plantilla(camp))
    except Exception:                                                      # noqa: BLE001
        out["plantilla"] = None
    return out


@router.post("/api/vacaciones/{camp}/{id_}/autorizar")
async def autorizar(camp: str, id_: str, request: Request, background: BackgroundTasks):
    s = _require_session(request)
    if _perfil(s) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede autorizar vacaciones.")
    _resolver(camp, s)
    try:
        it = await asyncio.to_thread(vacaciones.autorizar, camp, id_, s.get("correo") or "desconocido", s.get("nombre") or "")
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log.info("vacaciones %s: %s autorizó %s", camp, s.get("correo"), id_)
    background.add_task(nvac.notify, "autorizada", it, _quien(s))
    return avisos(request)


class RechazoIn(BaseModel):
    motivo: str = Field(min_length=1, max_length=300)


@router.post("/api/vacaciones/{camp}/{id_}/rechazar")
async def rechazar(camp: str, id_: str, body: RechazoIn, request: Request, background: BackgroundTasks):
    s = _require_session(request)
    if _perfil(s) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede rechazar vacaciones.")
    _resolver(camp, s)
    try:
        it = await asyncio.to_thread(vacaciones.rechazar, camp, id_, s.get("correo") or "desconocido", body.motivo, s.get("nombre") or "")
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log.info("vacaciones %s: %s rechazó %s", camp, s.get("correo"), id_)
    background.add_task(nvac.notify, "rechazada", it, _quien(s))
    return avisos(request)


# ---------------------------------------------------------------- correcciones de incidencias (19.0.3)
def _mias_cor(a: Dict[str, Any]) -> Dict[str, Any]:
    return {"items": correcciones.de_agente(a["camp"], a["num"]), "opciones": [{"codigo": k, "texto": v} for k, v in correcciones.PEDIBLES.items()], "max_atras": correcciones.MAX_ATRAS_DIAS}


@router.get("/api/agente/correcciones")
def mis_correcciones(request: Request):
    return _mias_cor(_agente(request))


class CorreccionIn(BaseModel):
    fecha: str = Field(min_length=10, max_length=10)
    pedido: str = Field(min_length=2, max_length=4)
    motivo: str = Field(min_length=1, max_length=400)


@router.post("/api/agente/correcciones")
async def pedir_correccion(body: CorreccionIn, request: Request, background: BackgroundTasks):
    a = _agente(request)
    try:
        it = await asyncio.to_thread(correcciones.solicitar, a["camp"], a["num"], a["nombre"], body.fecha, body.pedido, body.motivo)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log.info("correcciones %s: solicitud %s de %s (%s)", a["camp"], it["id"], a["nombre"], it["fecha"])
    background.add_task(ncor.notify, "solicitada", it, a["nombre"])
    return _mias_cor(a)


@router.post("/api/agente/correcciones/{id_}/cancelar")
async def cancelar_correccion(id_: str, request: Request):
    a = _agente(request)
    try:
        await asyncio.to_thread(correcciones.cancelar, a["camp"], id_, a["num"])
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return _mias_cor(a)


# 19.0.5: el supervisor pide la corrección de SUS incidencias (Liderazgo y administración); las resuelve Dirección
def _sup_propio(request: Request) -> Dict[str, Any]:
    s = _require_session(request)
    if _perfil(s) != Perfil.SUPERVISOR:
        raise HTTPException(status_code=403, detail="Solo el supervisor pide la corrección de sus propias incidencias.")
    p = permisos.lider_propio(s)
    if not p or not p.get("emp"):
        raise HTTPException(status_code=403, detail="No te reconozco en Liderazgo y administración. Pide que revisen tu alta.")
    return {"num": str(p["emp"]), "camp": "lider", "nombre": p.get("cn") or p.get("dn") or ""}


@router.get("/api/supervisor/correcciones")
def mis_correcciones_sup(request: Request):
    return _mias_cor(_sup_propio(request))


@router.post("/api/supervisor/correcciones")
async def pedir_correccion_sup(body: CorreccionIn, request: Request, background: BackgroundTasks):
    a = _sup_propio(request)
    try:
        it = await asyncio.to_thread(correcciones.solicitar, a["camp"], a["num"], a["nombre"], body.fecha, body.pedido, body.motivo)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log.info("correcciones lider: solicitud %s de %s (%s)", it["id"], a["nombre"], it["fecha"])
    background.add_task(ncor.notify, "solicitada", it, a["nombre"])
    return _mias_cor(a)


@router.post("/api/supervisor/correcciones/{id_}/cancelar")
async def cancelar_correccion_sup(id_: str, request: Request):
    a = _sup_propio(request)
    try:
        await asyncio.to_thread(correcciones.cancelar, a["camp"], id_, a["num"])
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return _mias_cor(a)


class ResolverCorreccionIn(BaseModel):
    codigo: Optional[str] = Field(default=None, max_length=4)       # sin código = aprobar lo que pidió el agente; con código = corregir con esa incidencia
    nota: Optional[str] = Field(default=None, max_length=300)


@router.post("/api/correcciones/{camp}/{id_}/resolver")
async def resolver_correccion(camp: str, id_: str, body: ResolverCorreccionIn, request: Request, background: BackgroundTasks):
    s = _require_session(request)
    if _perfil(s) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede resolver correcciones.")
    _resolver(camp, s)
    try:
        it = await asyncio.to_thread(correcciones.resolver, camp, id_, s.get("correo") or "desconocido", s.get("nombre") or "", body.codigo, body.nota or "")
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log.info("correcciones %s: %s resolvió %s como %s", camp, s.get("correo"), id_, it.get("estado"))
    background.add_task(ncor.notify, it["estado"], it, _quien(s))
    return avisos(request)


class RechazoCorreccionIn(BaseModel):
    motivo: str = Field(min_length=1, max_length=300)


@router.post("/api/correcciones/{camp}/{id_}/rechazar")
async def rechazar_correccion(camp: str, id_: str, body: RechazoCorreccionIn, request: Request, background: BackgroundTasks):
    s = _require_session(request)
    if _perfil(s) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede resolver correcciones.")
    _resolver(camp, s)
    try:
        it = await asyncio.to_thread(correcciones.rechazar, camp, id_, s.get("correo") or "desconocido", body.motivo, s.get("nombre") or "")
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    background.add_task(ncor.notify, "rechazada", it, _quien(s))
    return avisos(request)


# ---------------------------------------------------------------- saldos de vacaciones (18.28)
@router.get("/api/vacaciones/saldos")
def saldos_resumen(request: Request):
    """Estado del archivo de saldos (quién lo cargó, con qué corte, cuántas personas). Solo Dirección."""
    s = _require_session(request)
    if _perfil(s) != Perfil.DIRECCION:
        raise HTTPException(status_code=403, detail="Solo Dirección ve el archivo de saldos.")
    from app.routers import asistencia as ra
    out = saldos.resumen()
    if out.get("cargado"):
        out["por_num"] = saldos.todos({c: store.load(c) for c in sorted(ra._campanas())})
    return out


@router.post("/api/vacaciones/saldos")
async def saldos_cargar(request: Request, archivo: UploadFile = File(...), corte: Optional[str] = Form(None)):
    """Dirección carga el Excel de vacaciones de Recursos Humanos: sustituye al saldo vigente. `corte` (AAAA-MM-DD) es la fecha a la que corresponde el
    total del archivo: lo que se capture como vacaciones DESPUÉS de esa fecha (y hasta hoy) se descuenta. Si no se da, es hoy."""
    s = _require_session(request)
    if _perfil(s) != Perfil.DIRECCION:
        raise HTTPException(status_code=403, detail="Solo Dirección puede cargar los saldos de vacaciones.")
    raw = await archivo.read(parser.MAX_UPLOAD_BYTES + 1)
    if len(raw) > parser.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="El archivo es demasiado grande.")
    fcorte = None
    if corte and corte.strip():
        try:
            fcorte = dt.date.fromisoformat(corte.strip())
        except ValueError:
            raise HTTPException(status_code=400, detail="La fecha de corte debe ir como AAAA-MM-DD.")
        if fcorte > saldos.hoy_local():
            raise HTTPException(status_code=400, detail="La fecha de corte no puede ser futura.")
    try:
        r = await asyncio.to_thread(saldos.importar, raw, archivo.filename or "vacaciones.xlsx", _quien(s), fcorte)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log.info("vacaciones: %s cargó saldos (%s personas, corte %s)", s.get("correo"), r["empleados"], r["corte"])
    return {**r, **saldos_resumen(request)}


@router.get("/api/vacaciones/saldos/{camp}")
def saldos_de_campana(camp: str, request: Request):
    """Días disponibles de las personas de una campaña, para la tabla de Asistencia del supervisor (solo su campaña, o Dirección)."""
    s = _require_session(request)
    if _perfil(s) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no ve los saldos de vacaciones.")
    from app.routers import asistencia as ra
    if camp not in ra._campanas():
        raise HTTPException(status_code=404, detail="Campaña sin asistencia habilitada.")
    if _perfil(s) != Perfil.DIRECCION and not permisos.puede_modificar(camp, s):
        raise HTTPException(status_code=403, detail="Solo el supervisor de esta campaña (o Dirección) ve sus saldos.")
    try:
        plant = roster.plantilla(camp) if camp != "lider" else {}
    except Exception:                                                      # noqa: BLE001
        plant = {}
    return {"corte": (saldos.cargar() or {}).get("corte"), "saldos": saldos.lista(camp, store.load(camp), plant)}
