"""Solicitudes de vacaciones del agente (parche 18.24).

Flujo: el agente solicita desde su pantalla → queda «pendiente» (el supervisor de su campaña no la ha autorizado) → el supervisor (o Dirección) la autoriza o la
rechaza con un motivo → al autorizar, cada día del rango queda marcado como V (vacaciones) en Asistencia, igual que si el supervisor lo hubiera capturado.
Aviso por correo a Ramsés y a Jeremy en los tres momentos (ver app/notify/vacaciones.py) y aviso dentro del dash al supervisor y a Dirección.

Reglas (las mismas de Asistencia, lineamiento de Jeremy):
  - Las vacaciones se solicitan con 14 días naturales de anticipación (ASISTENCIA_VAC_DIAS). Al agente que pide antes se le dice solo cuál es la primera fecha que
    puede elegir; la vacación urgente (VU) NO se le menciona: la registra el supervisor en Asistencia y eso ya avisa a Dirección.
  - Al autorizar se aplica la regla con la fecha en que se solicitó (no con la de hoy), así una solicitud válida no se cae por tardarse el supervisor en autorizarla.

Dónde se guarda: un archivo por campaña junto al de Asistencia (data/asistencia/<campaña>.vacaciones.json), con candado y escritura atómica. Sin tablas ni SQL.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import secrets
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.asistencia import store

TZ = ZoneInfo("America/Mexico_City")
MAX_DIAS = 30                                       # una solicitud no puede pasar de 30 días naturales
MAX_PENDIENTES = 3                                  # por persona
MAX_ADELANTE_DIAS = 365
MAX_MOTIVO = 200
ESTADOS = ("pendiente", "autorizada", "rechazada", "cancelada")


def _ruta(camp: str) -> str:
    return store._path(camp, "vacaciones.json")


@contextlib.contextmanager
def _candado(camp: str):
    with open(store._path(camp, "vac.lock"), "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def _cargar(camp: str) -> Dict[str, Any]:
    try:
        with open(_ruta(camp), "r", encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("items", [])
        d.setdefault("version", 0)
        return d
    except FileNotFoundError:
        return {"version": 0, "items": []}


def _guardar(camp: str, d: Dict[str, Any]) -> None:
    d["version"] = int(d.get("version") or 0) + 1
    store._atomic_write(_ruta(camp), json.dumps(d, ensure_ascii=False))


def version(camp: str) -> int:
    return int(_cargar(camp).get("version") or 0)


def _ahora() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def hoy_local() -> dt.date:
    return dt.datetime.now(TZ).date()


def primera_fecha(hoy: Optional[dt.date] = None) -> dt.date:
    return (hoy or hoy_local()) + dt.timedelta(days=max(0, store.VAC_ANTICIPACION_DIAS))


def fmt(d: dt.date) -> str:
    return f"{d.day:02d}/{d.month:02d}/{d.year}"


def _fecha(v: Any) -> dt.date:
    try:
        return dt.date.fromisoformat(str(v))
    except (TypeError, ValueError):
        raise ValueError("Fecha inválida.")


def _publico(it: Dict[str, Any]) -> Dict[str, Any]:
    """Lo que viaja al navegador (sin el número de empleado del agente)."""
    return {k: v for k, v in it.items() if k not in ("num", "creada_fecha", "resuelta_por_correo")}


def _se_cruzan(a0: str, a1: str, b0: str, b1: str) -> bool:
    return a0 <= b1 and b0 <= a1


def solicitar(camp: str, num: str, nombre: str, desde: str, hasta: str, hoy: Optional[dt.date] = None) -> Dict[str, Any]:
    """Crea la solicitud (pendiente). ValueError con un mensaje para la persona si no procede."""
    hoy = hoy or hoy_local()
    a, b = _fecha(desde), _fecha(hasta or desde)
    if b < a:
        raise ValueError("La fecha final no puede ser anterior a la inicial.")
    n = (b - a).days + 1
    if n > MAX_DIAS:
        raise ValueError(f"Una solicitud no puede pasar de {MAX_DIAS} días. Si necesitas más, haz otra solicitud.")
    primera = primera_fecha(hoy)
    if a < primera:
        raise ValueError(f"Las vacaciones se solicitan con {store.VAC_ANTICIPACION_DIAS} días naturales de anticipación. La primera fecha que puedes elegir es el {fmt(primera)}.")
    if a > hoy + dt.timedelta(days=MAX_ADELANTE_DIAS):
        raise ValueError("Esa fecha queda demasiado lejos. Elige una dentro del próximo año.")
    from app.asistencia import saldos
    saldos.revisa_solicitud(camp, num, nombre, a.isoformat(), b.isoformat())          # 18.28: sin días disponibles no se puede pedir (ValueError con el mensaje para la persona)
    with _candado(camp):
        d = _cargar(camp)
        propios = [x for x in d["items"] if x["num"] == num and x["estado"] in ("pendiente", "autorizada")]
        if any(_se_cruzan(desde, hasta or desde, x["desde"], x["hasta"]) and x["hasta"] >= hoy.isoformat() for x in propios):
            raise ValueError("Ya tienes una solicitud que se cruza con esas fechas.")
        if sum(1 for x in propios if x["estado"] == "pendiente") >= MAX_PENDIENTES:
            raise ValueError(f"Ya tienes {MAX_PENDIENTES} solicitudes esperando respuesta. Espera a que las resuelvan antes de pedir otra.")
        it = {"id": "v-" + secrets.token_hex(5), "camp": camp, "num": num, "nombre": nombre, "desde": a.isoformat(), "hasta": b.isoformat(), "dias": n,
              "estado": "pendiente", "creada": _ahora(), "creada_fecha": hoy.isoformat(), "resuelta": None, "resuelta_por": None, "motivo_rechazo": None}
        d["items"].append(it)
        _guardar(camp, d)
    return it


def listar(camp: str, num: Optional[str] = None) -> List[Dict[str, Any]]:
    items = _cargar(camp)["items"]
    if num is not None:
        items = [x for x in items if x["num"] == num]
    return sorted(items, key=lambda x: (x["desde"], x["creada"]), reverse=True)


def de_agente(camp: str, num: str) -> List[Dict[str, Any]]:
    """Solicitudes de la persona para su pantalla: las vigentes y las de los últimos 90 días."""
    corte = (hoy_local() - dt.timedelta(days=90)).isoformat()
    return [_publico(x) for x in listar(camp, num) if x["hasta"] >= corte]


def pendientes(camp: str) -> List[Dict[str, Any]]:
    return sorted((x for x in listar(camp) if x["estado"] == "pendiente"), key=lambda x: x["creada"])      # las más antiguas primero


def recientes(camp: str, dias: int = 7) -> List[Dict[str, Any]]:
    """Resueltas (autorizadas o rechazadas) en los últimos `dias` días: lo que ve Dirección en su campana."""
    corte = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=dias)).isoformat(timespec="seconds")
    return [x for x in listar(camp) if x["estado"] in ("autorizada", "rechazada") and (x.get("resuelta") or "") >= corte]


def _buscar(d: Dict[str, Any], id_: str) -> Dict[str, Any]:
    it = next((x for x in d["items"] if x["id"] == id_), None)
    if it is None:
        raise LookupError("No encontré esa solicitud.")
    return it


def cancelar(camp: str, id_: str, num: str) -> Dict[str, Any]:
    """El agente retira su solicitud mientras sigue pendiente."""
    with _candado(camp):
        d = _cargar(camp)
        it = _buscar(d, id_)
        if it["num"] != num:
            raise LookupError("No encontré esa solicitud.")
        if it["estado"] != "pendiente":
            raise ValueError("Esa solicitud ya fue resuelta; ya no se puede retirar desde aquí. Habla con tu supervisor.")
        it["estado"], it["resuelta"], it["resuelta_por"] = "cancelada", _ahora(), "agente"
        _guardar(camp, d)
    return it


def autorizar(camp: str, id_: str, quien: str, quien_nombre: str = "") -> Dict[str, Any]:
    """Autoriza: marca V cada día del rango en Asistencia (con la fecha de la solicitud para la regla de 14 días) y deja la solicitud autorizada.
    ValueError si ya no está pendiente o si Asistencia no acepta el rango."""
    with _candado(camp):
        it = dict(_buscar(_cargar(camp), id_))
    if it["estado"] != "pendiente":
        raise ValueError({"autorizada": "Esa solicitud ya estaba autorizada.", "rechazada": "Esa solicitud ya fue rechazada.", "cancelada": "El agente retiró esa solicitud."}.get(it["estado"], "Esa solicitud ya no está pendiente."))
    from app.asistencia import saldos
    saldos.revisa_solicitud(camp, it["num"], it["nombre"], it["desde"], it["hasta"], excluir_id=id_, tercera=True)          # 18.28: al autorizar se vuelve a revisar (pudo gastar días por otro lado)
    store.apply_incidencia(camp, quien, [it["nombre"]], it["desde"], it["hasta"], "V", None, None, hoy=_fecha(it["creada_fecha"]))      # sin `info`: el correo propio de vacaciones sustituye al genérico de incidencias
    with _candado(camp):
        d = _cargar(camp)
        cur = _buscar(d, id_)
        if cur["estado"] != "pendiente":
            return cur                                                       # alguien la resolvió en el mismo momento: no se pisa
        cur["estado"], cur["resuelta"], cur["resuelta_por"] = "autorizada", _ahora(), quien_nombre or quien
        cur["resuelta_por_correo"] = quien
        _guardar(camp, d)
        return cur


def rechazar(camp: str, id_: str, quien: str, motivo: str, quien_nombre: str = "") -> Dict[str, Any]:
    motivo = re.sub(r"\s+", " ", str(motivo or "")).strip()[:MAX_MOTIVO]
    if not motivo:
        raise ValueError("Escribe el motivo del rechazo; el agente lo verá.")
    with _candado(camp):
        d = _cargar(camp)
        it = _buscar(d, id_)
        if it["estado"] != "pendiente":
            raise ValueError({"autorizada": "Esa solicitud ya estaba autorizada.", "rechazada": "Esa solicitud ya fue rechazada.", "cancelada": "El agente retiró esa solicitud."}.get(it["estado"], "Esa solicitud ya no está pendiente."))
        it["estado"], it["resuelta"], it["resuelta_por"], it["motivo_rechazo"] = "rechazada", _ahora(), quien_nombre or quien, motivo
        it["resuelta_por_correo"] = quien
        _guardar(camp, d)
        return it
