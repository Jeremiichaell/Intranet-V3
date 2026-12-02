"""Solicitudes de corrección de una incidencia del agente (parche 19.0.3).

Flujo: el agente ve su récord, toca un día pasado y pide que lo revisen («me corresponde asistencia», «falta justificada», «incapacidad», «descanso» o solo «revísenlo»)
con un motivo → queda «pendiente» → su supervisor (o Dirección) la APRUEBA (se aplica lo que el agente pidió), la CORRIGE (elige él la incidencia correcta) o la RECHAZA con un
motivo → el agente ve la respuesta en su pantalla. Aviso por correo a Ramsés y a Jeremy en cada paso (app/notify/correcciones.py).
Las vacaciones tienen su propio flujo (asistencia/vacaciones.py); aquí no se piden.

Se guarda en un archivo por campaña junto al de Asistencia (data/asistencia/<campaña>.correcciones.json), con candado y escritura atómica. Sin tablas ni SQL.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import re
import secrets
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.asistencia import registro, store

TZ = ZoneInfo("America/Mexico_City")
ESTADOS = ("pendiente", "aprobada", "corregida", "rechazada", "cancelada")
PEDIBLES = {"AM": "Me corresponde asistencia", "FJ": "Falta justificada", "INCG": "Incapacidad", "D": "Descanso", "REV": "Solo que lo revisen"}
RESUELVE = {"AM": "Asistencia (puesta a mano)", "RM": "Retardo (puesto a mano)", "D": "Descanso", "FJ": "Falta justificada", "FI": "Falta injustificada", "INCG": "Incapacidad"}
MAX_PENDIENTES = 5
MAX_ATRAS_DIAS = 45                                 # solo se pide revisar lo reciente
MAX_MOTIVO = 300


def _ruta(camp: str) -> str:
    return store._path(camp, "correcciones.json")


@contextlib.contextmanager
def _candado(camp: str):
    with open(store._path(camp, "cor.lock"), "a+") as lf:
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


def _ahora() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def hoy_local() -> dt.date:
    return dt.datetime.now(TZ).date()


def _txt(s: Any, n: int) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


def _publico(it: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: v for k, v in it.items() if k not in ("num", "resuelta_por_correo")}
    out["pedido_texto"] = PEDIBLES.get(it.get("pedido"), it.get("pedido"))
    out["actual_texto"] = registro.TEXTO.get(it.get("actual")) or ("Sin registro" if not it.get("actual") else it["actual"])
    out["final_texto"] = RESUELVE.get(it.get("final")) if it.get("final") else None
    return out


def solicitar(camp: str, num: str, nombre: str, fecha: str, pedido: str, motivo: str, hoy: Optional[dt.date] = None) -> Dict[str, Any]:
    hoy = hoy or hoy_local()
    try:
        f = dt.date.fromisoformat(str(fecha))
    except ValueError:
        raise ValueError("Fecha inválida.")
    if pedido not in PEDIBLES:
        raise ValueError("Elige lo que te corresponde.")
    if f > hoy:
        raise ValueError("Solo puedes pedir la revisión de un día que ya pasó (o de hoy).")
    if f < max(dt.date.fromisoformat(registro.DESDE), hoy - dt.timedelta(days=MAX_ATRAS_DIAS)):
        raise ValueError(f"Solo se revisan los últimos {MAX_ATRAS_DIAS} días. Habla con tu supervisor.")
    motivo = _txt(motivo, MAX_MOTIVO)
    if len(motivo) < 5:
        raise ValueError("Cuéntale a tu supervisor qué pasó (mínimo unas palabras): lo verá al revisar.")
    c = (registro.codigos(camp, num, nombre, f.isoformat(), f.isoformat(), hoy=hoy).get(f.isoformat()) or {}).get("c")
    if c == pedido or (pedido == "AM" and c in ("A", "AM")):
        raise ValueError("Ese día ya aparece así en tu récord.")
    with _candado(camp):
        d = _cargar(camp)
        propios = [x for x in d["items"] if x["num"] == num and x["estado"] == "pendiente"]
        if any(x["fecha"] == f.isoformat() for x in propios):
            raise ValueError("Ya pediste la revisión de ese día; tu supervisor aún no responde.")
        if len(propios) >= MAX_PENDIENTES:
            raise ValueError(f"Ya tienes {MAX_PENDIENTES} revisiones esperando respuesta. Espera a que las resuelvan antes de pedir otra.")
        it = {"id": "c-" + secrets.token_hex(5), "camp": camp, "num": num, "nombre": nombre, "fecha": f.isoformat(), "actual": c, "pedido": pedido, "motivo": motivo,
              "estado": "pendiente", "creada": _ahora(), "resuelta": None, "resuelta_por": None, "final": None, "nota": None}
        d["items"].append(it)
        _guardar(camp, d)
    return it


def listar(camp: str, num: Optional[str] = None) -> List[Dict[str, Any]]:
    items = _cargar(camp)["items"]
    if num is not None:
        items = [x for x in items if x["num"] == num]
    return sorted(items, key=lambda x: (x["fecha"], x["creada"]), reverse=True)


def de_agente(camp: str, num: str) -> List[Dict[str, Any]]:
    corte = (hoy_local() - dt.timedelta(days=90)).isoformat()
    return [_publico(x) for x in listar(camp, num) if x["fecha"] >= corte]


def pendientes(camp: str) -> List[Dict[str, Any]]:
    return sorted((x for x in listar(camp) if x["estado"] == "pendiente"), key=lambda x: x["creada"])


def recientes(camp: str, dias: int = 7) -> List[Dict[str, Any]]:
    corte = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=dias)).isoformat(timespec="seconds")
    return [x for x in listar(camp) if x["estado"] in ("aprobada", "corregida", "rechazada") and (x.get("resuelta") or "") >= corte]


def _buscar(d: Dict[str, Any], id_: str) -> Dict[str, Any]:
    it = next((x for x in d["items"] if x["id"] == id_), None)
    if it is None:
        raise LookupError("No encontré esa solicitud.")
    return it


def _ya(it: Dict[str, Any]) -> str:
    return {"aprobada": "Esa solicitud ya estaba aprobada.", "corregida": "Esa solicitud ya fue corregida.", "rechazada": "Esa solicitud ya fue rechazada.",
            "cancelada": "El agente retiró esa solicitud."}.get(it["estado"], "Esa solicitud ya no está pendiente.")


def cancelar(camp: str, id_: str, num: str) -> Dict[str, Any]:
    with _candado(camp):
        d = _cargar(camp)
        it = _buscar(d, id_)
        if it["num"] != num:
            raise LookupError("No encontré esa solicitud.")
        if it["estado"] != "pendiente":
            raise ValueError("Esa solicitud ya fue resuelta; ya no se puede retirar desde aquí.")
        it["estado"], it["resuelta"], it["resuelta_por"] = "cancelada", _ahora(), "agente"
        _guardar(camp, d)
    return it


def _aplica(camp: str, it: Dict[str, Any], codigo: str, quien: str, nota: str) -> None:
    """Pone la incidencia en Asistencia (sin `info`: el correo propio de correcciones sustituye al genérico de incidencias)."""
    motivo = nota or it.get("motivo") or None
    if codigo == "FJ" and not motivo:
        raise ValueError("La falta justificada lleva motivo.")
    store.apply_incidencia(camp, quien, [it["nombre"]], it["fecha"], it["fecha"], codigo, None, motivo)


def resolver(camp: str, id_: str, quien: str, quien_nombre: str = "", codigo: Optional[str] = None, nota: str = "") -> Dict[str, Any]:
    """Aprueba (sin `codigo`: se aplica lo que pidió el agente) o corrige (con `codigo`: la incidencia que elige el supervisor)."""
    nota = _txt(nota, MAX_MOTIVO)
    with _candado(camp):
        it = dict(_buscar(_cargar(camp), id_))
    if it["estado"] != "pendiente":
        raise ValueError(_ya(it))
    if codigo is None:
        if it["pedido"] == "REV":
            raise ValueError("El agente solo pidió que lo revisen: elige tú la incidencia correcta (Corregir).")
        final, estado = it["pedido"], "aprobada"
    else:
        if codigo not in RESUELVE:
            raise ValueError("Incidencia no válida.")
        final, estado = codigo, ("aprobada" if codigo == it["pedido"] else "corregida")
    _aplica(camp, it, final, quien, nota)
    with _candado(camp):
        d = _cargar(camp)
        cur = _buscar(d, id_)
        if cur["estado"] != "pendiente":
            return cur
        cur["estado"], cur["final"], cur["nota"] = estado, final, nota or None
        cur["resuelta"], cur["resuelta_por"], cur["resuelta_por_correo"] = _ahora(), quien_nombre or quien, quien
        _guardar(camp, d)
        return cur


def rechazar(camp: str, id_: str, quien: str, motivo: str, quien_nombre: str = "") -> Dict[str, Any]:
    motivo = _txt(motivo, MAX_MOTIVO)
    if not motivo:
        raise ValueError("Escribe el motivo; el agente lo verá.")
    with _candado(camp):
        d = _cargar(camp)
        it = _buscar(d, id_)
        if it["estado"] != "pendiente":
            raise ValueError(_ya(it))
        it["estado"], it["resuelta"], it["resuelta_por"], it["nota"] = "rechazada", _ahora(), quien_nombre or quien, motivo
        it["resuelta_por_correo"] = quien
        _guardar(camp, d)
        return it
