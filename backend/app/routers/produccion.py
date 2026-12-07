"""Producción y Pendientes de las campañas dadas de alta desde el dashboard (prototipo 18.30, Sprint 1).

    GET    /api/produccion/{slug}/estado        ¿está configurada?, su cuestionario, si quien pregunta puede configurar, lotes cargados
    POST   /api/produccion/{slug}/config        guarda el cuestionario                                 (solo quien crea campañas)
    DELETE /api/produccion/{slug}               quita configuración y datos                            (solo quien crea campañas)
    GET    /api/produccion/{slug}/layout.xlsx   layout generado con las respuestas
    POST   /api/produccion/{slug}/carga         lee el Excel; con aplicar=1 lo guarda (queda como lote y se puede deshacer)
    POST   /api/produccion/{slug}/demo          datos de ejemplo para ver la vista llena            (solo quien crea campañas)
    POST   /api/produccion/{slug}/deshacer/{lote}
    GET    /api/produccion/{slug}/resumen       lo que pintan Producción y Pendientes (mes y zona opcionales)
Supervisor y Dirección leen; Conekta no pasa por aquí (sigue con su bitácora).
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from app.campanas import store
from app.config import config as cfg_app
from app.produccion import motor
from app.routers.campanas import _sesion

router = APIRouter(prefix="/api/produccion", tags=["produccion"])


def _camp(slug: str) -> Dict[str, Any]:
    d = store.definidas().get(slug)
    if not d:
        raise HTTPException(404, "Esa campaña no existe o no usa este módulo.")
    return d


def _creador(request: Request) -> dict:
    s = _sesion(request)
    if not store.puede_crear(s.get("correo")):
        raise HTTPException(403, "Solo Jeremy o Ramsés configuran la producción de una campaña.")
    return s


def _equipo(slug: str) -> Dict[str, str]:
    """{No. de empleado: nombre} de los agentes de la campaña (de ahí sale el nombre que se llena solo en el layout)."""
    return {str(p.get("emp") or ""): str(p.get("dn") or "").strip() for p in store.agentes_de(slug) if p.get("emp")}


def _equipo_con_supervisores(slug: str) -> Dict[str, str]:
    """Igual que _equipo, más los supervisores: en Mesa de Facturación Janet también trabaja piezas (Intercos y Complementos) y su producción debe llevar su nombre."""
    out = {str(p.get("emp") or ""): str(p.get("dn") or "").strip() for p in store.personal(slug) if p.get("emp") and p.get("rol") == "supervisor"}
    out.update(_equipo(slug))
    return out


def _hoy() -> dt.date:
    return dt.datetime.now(ZoneInfo(cfg_app.timezone)).date()


class ConfigIn(BaseModel):
    unidad: str = ""
    pendientes: bool = True
    horas: bool = True
    zonas_modo: str = "no"
    zonas: str = ""
    procesos_modo: str = "no"
    procesos: str = ""
    sla_unidad: str = "dias_habiles"
    sla_valor: int = 3
    sla_meta: int = 90
    sla_procesos: Dict[str, Dict[str, Any]] = {}


@router.get("/normalizar")
def normalizar(request: Request, texto: str = ""):
    """Limpia y corrige el nombre de lo que manejan (mayúscula inicial, «targetas» -> «Tarjetas»)."""
    _sesion(request)
    t = motor.corregir_unidad(texto)
    return {"texto": t, "cambio": t != " ".join(texto.split())}


@router.get("/{slug}/estado")
def estado(slug: str, request: Request):
    s = _sesion(request)
    d = _camp(slug)
    c = motor.config(slug)
    return {"slug": slug, "nombre": d["nombre"], "configurada": bool(c), "config": c, "puede_configurar": store.puede_crear(s.get("correo")),
            "columnas": motor.columnas(c) if c else [], "lotes": motor.lotes(slug) if c else [], "tiene_datos": motor.tiene_datos(slug) if c else False}


@router.post("/{slug}/config")
def guardar(slug: str, body: ConfigIn, request: Request):
    s = _creador(request)
    _camp(slug)
    er, datos = motor.validar_config(body.model_dump())
    if er:
        raise HTTPException(422, detail={"mensaje": " ".join(er)})
    c = motor.guardar_config(slug, datos, str(s.get("correo", "")).lower())
    return {"ok": True, "config": c, "columnas": motor.columnas(c)}


class ModuloIn(BaseModel):
    modulo: str
    activo: bool = True


@router.post("/{slug}/modulo")
def modulo(slug: str, body: ModuloIn, request: Request):
    """Enciende o apaga Pendientes o KPIs de la campaña (solo quien crea campañas). No borra datos."""
    _creador(request)
    _camp(slug)
    c = motor.fijar_modulo(slug, body.modulo, body.activo)
    if c is None:
        raise HTTPException(409, "Ese módulo no se puede cambiar: configura primero la producción.")
    return {"ok": True, "config": c}


@router.delete("/{slug}")
def quitar(slug: str, request: Request):
    _creador(request)
    _camp(slug)
    motor.quitar_config(slug)
    return {"ok": True}


@router.get("/{slug}/layout.xlsx")
def layout(slug: str, request: Request):
    _sesion(request)
    d = _camp(slug)
    c = motor.config(slug)
    if not c:
        raise HTTPException(409, "Primero responde el cuestionario de producción.")
    return Response(motor.plantilla_xlsx(d["nombre"], c, _equipo(slug)), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="Layout_Produccion_{slug}.xlsx"', "Cache-Control": "no-store"})


@router.post("/{slug}/carga")
async def carga(slug: str, request: Request, archivo: UploadFile = File(...), aplicar: int = Form(0)):
    s = _sesion(request)
    _camp(slug)
    c = motor.config(slug)
    if not c:
        raise HTTPException(409, "Primero responde el cuestionario de producción.")
    contenido = await archivo.read()
    if len(contenido) > 15 * 1024 * 1024:
        raise HTTPException(413, "El archivo pesa más de 15 MB.")
    r = motor.leer_xlsx(contenido, c, _equipo(slug))
    prev = {"filas": len(r["filas"]), "errores": r["errores"], "n_errores": r.get("n_errores", len(r["errores"])), "avisos": r["avisos"], "muestra": r["filas"][:5],
            "ejemplo": motor.resumen_carga(r["filas"], c, motor.existentes(slug)) if r["filas"] else {}}
    if not aplicar:
        return dict(prev, aplicado=False)
    if not r["filas"]:                                                                  # como en Conekta: se cargan solo las filas buenas; si no hay ninguna, no hay nada que cargar
        raise HTTPException(409, detail={"mensaje": "No hay filas válidas para cargar: corrige los errores del archivo y vuelve a subirlo.", **prev})
    res = motor.cargar(slug, r["filas"], (archivo.filename or "layout.xlsx")[:120], str(s.get("correo", "")).lower(), nombre=str(s.get("nombre") or ""))
    return dict(prev, aplicado=True, lote=res["lote"], omitidas=prev["n_errores"])


@router.post("/{slug}/demo")
def demo(slug: str, request: Request):
    s = _creador(request)
    _camp(slug)
    c = motor.config(slug)
    if not c:
        raise HTTPException(409, "Primero responde el cuestionario de producción.")
    nums = [str(p.get("emp") or p.get("num") or "") for p in store.agentes_de(slug)]
    return motor.generar_demo(slug, c, [n for n in nums if n], _hoy(), str(s.get("correo", "")).lower())


@router.post("/{slug}/deshacer/{lote}")
def deshacer(slug: str, lote: int, request: Request):
    _sesion(request)
    _camp(slug)
    if not motor.deshacer_lote(slug, lote, str(request.session.get("correo", "")).lower()):
        raise HTTPException(404, "Ese lote ya no existe.")
    return {"ok": True}


@router.get("/{slug}/periodo")
def periodo(slug: str, request: Request, zona: Optional[str] = None, mes: Optional[str] = None, dia: Optional[int] = None, proceso: Optional[str] = None):
    """Producción y Pendientes con la forma de los datos de Conekta, para el periodo del selector Día / Mes / Año (para pintarlos con el mismo diseño)."""
    _sesion(request)
    _camp(slug)
    c = motor.config(slug)
    if not c:
        return {"configurada": False}
    out = motor.periodo(slug, c, zona or None, _hoy(), _equipo_con_supervisores(slug), mes, dia, proceso or None)
    return {"configurada": True, "hay": bool(out), **(out or {})}


@router.get("/{slug}/pendientes.xlsx")
def pendientes_excel(slug: str, request: Request, mes: Optional[str] = None, dia: Optional[int] = None, zona: Optional[str] = None, proceso: Optional[str] = None):
    """Excel con los pendientes (Pendiente y Escalado) al corte del periodo que se está viendo; lo mismo que baja Conekta, para cualquier campaña."""
    _sesion(request)
    d = _camp(slug)
    c = motor.config(slug)
    if not c:
        raise HTTPException(409, "Primero responde el cuestionario de producción.")
    datos, nombre = motor.pendientes_xlsx(slug, d["nombre"], c, _hoy(), _equipo(slug), mes, dia, zona or None, proceso or None)
    return Response(datos, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"', "Cache-Control": "no-store"})


@router.get("/{slug}/resumen")
def resumen(slug: str, request: Request, mes: Optional[str] = None, zona: Optional[str] = None):
    _sesion(request)
    _camp(slug)
    c = motor.config(slug)
    if not c:
        return {"configurada": False}
    out = motor.resumen(slug, c, mes, zona or None, _hoy())
    out["configurada"] = True
    out["config"] = c
    return out
