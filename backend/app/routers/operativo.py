"""Modo operativo de supervisores (parche 19.1).

    GET    /operativo                       pantalla (la del agente, sin auxiliares: solo «Conectado» y «Registrar actividad»)
    GET    /api/operativo/estado            conexión de hoy y actividades del día
    POST   /api/operativo/conectar          abre la conexión de hoy (hora del servidor)
    POST   /api/operativo/salir             cierra la conexión
    POST   /api/operativo/actividad         registra una actividad: tipo, referencia opcional, inicio, fin y comentario obligatorio
    DELETE /api/operativo/actividad/{id}    quita una actividad del día

Solo para Supervisor y Dirección con sesión iniciada; cada quien ve y registra únicamente lo suyo.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.access.profiles import Perfil
from app.operativo import store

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


def _estado(s: Dict[str, Any]) -> Dict[str, Any]:
    t = store.ahora_local()
    fecha, hora = t.date().isoformat(), store.hhmm(t)
    d = store.dia(s["correo"], fecha)
    abierta = bool(d["ses"]) and d["ses"][-1].get("b") is None
    acts = sorted(d["acts"], key=lambda a: a["ini"])
    return {"nombre": s.get("nombre") or s["correo"], "correo": s["correo"], "fecha": fecha, "hora": hora, "conectado": abierta,
            "desde": d["ses"][-1]["a"] if abierta else None, "sesiones": d["ses"], "actividades": acts, "tipos": store.TIPOS,
            "min_conectado": store.minutos_en(d["ses"], hora), "min_actividades": sum(max(0, store.a_min(a["fin"]) - store.a_min(a["ini"])) for a in acts)}


@router.get("/operativo", response_class=HTMLResponse)
def pantalla(request: Request):
    if request.session.get("perfil") not in (Perfil.SUPERVISOR.value, Perfil.DIRECCION.value):
        return RedirectResponse("/")
    with open(os.path.join(_DIR, "frontend", "operativo.html"), encoding="utf-8") as f:
        html = f.read()
    with open(os.path.join(_DIR, "frontend", "auxiliares.html"), encoding="utf-8") as f:       # mismo diseño que la pantalla del agente
        css = re.search(r"<style>(.*?)</style>", f.read(), re.S)
    return HTMLResponse(html.replace("/*__AUX_CSS__*/", css.group(1) if css else ""), headers={"Cache-Control": "no-store"})


@router.get("/api/operativo/estado")
def estado(request: Request):
    return _estado(_yo(request))


@router.post("/api/operativo/conectar")
def conectar(request: Request):
    s = _yo(request)
    t = store.ahora_local()
    store.conectar(s["correo"], t.date().isoformat(), store.hhmm(t))
    return _estado(s)


@router.post("/api/operativo/salir")
def salir(request: Request):
    s = _yo(request)
    t = store.ahora_local()
    store.salir(s["correo"], t.date().isoformat(), store.hhmm(t))
    return _estado(s)


class Actividad(BaseModel):
    tipo: str = Field(..., max_length=40)
    ref: str = Field("", max_length=60)
    ini: str
    fin: str
    comentario: str = Field("", max_length=500)


@router.post("/api/operativo/actividad")
def registrar(body: Actividad, request: Request):
    s = _yo(request)
    if body.tipo not in store.TIPOS:
        raise HTTPException(422, "Elige un tipo de actividad.")
    if not (_HORA.match(body.ini) and _HORA.match(body.fin)):
        raise HTTPException(422, "Escribe la hora de inicio y la de fin.")
    if store.a_min(body.fin) <= store.a_min(body.ini):
        raise HTTPException(422, "La hora de fin debe ser después de la de inicio.")
    com = body.comentario.strip()
    if not com:
        raise HTTPException(422, "El comentario es obligatorio: cuenta brevemente qué hiciste.")
    t = store.ahora_local()
    if store.a_min(body.ini) > store.a_min(store.hhmm(t)):
        raise HTTPException(422, "La actividad no puede empezar en el futuro.")
    store.actividad(s["correo"], t.date().isoformat(), body.tipo, body.ref.strip(), body.ini, body.fin, com, store.hhmm(t))
    return _estado(s)


@router.delete("/api/operativo/actividad/{ident}")
def quitar(ident: str, request: Request):
    s = _yo(request)
    t = store.ahora_local()
    if not store.borrar(s["correo"], t.date().isoformat(), ident):
        raise HTTPException(404, "No encontré esa actividad.")
    return _estado(s)
