"""Almacén del modo operativo: un JSON por servidor con {correo: {AAAA-MM-DD: {"ses": [{"a": "HH:MM", "b": "HH:MM"|None}], "acts": [...]}}}.

Una persona, un día: las conexiones (ses) y las actividades (acts) con tipo, referencia opcional, inicio, fin y comentario.
La hora sale de la misma fuente que Auxiliares (hora de Ciudad de México), así que se puede fijar en pruebas.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from typing import Any, Dict, List, Optional

from app.asistencia import store as _asist
from app.auxiliares import store as _ax

TIPOS = ["Factura", "Generación de reporte", "Folio", "Revisión con el equipo", "Otro"]
_LOCK = threading.Lock()


def _ruta() -> str:
    d = os.environ.get("ASISTENCIA_DATA_DIR") or _asist.DEFAULT_DIR
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "operativo_supervisores.json")


def _leer() -> Dict[str, Any]:
    try:
        with open(_ruta(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _guardar(d: Dict[str, Any]) -> None:
    ruta = _ruta()
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, ruta)


def ahora_local() -> Any:
    return _ax.local(_ax.ahora())


def hhmm(t: Any) -> str:
    return "%02d:%02d" % (t.hour, t.minute)


def a_min(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def dia(correo: str, fecha: str) -> Dict[str, Any]:
    d = (_leer().get(correo.strip().lower()) or {}).get(fecha) or {}
    return {"ses": list(d.get("ses") or []), "acts": list(d.get("acts") or [])}


def _con_dia(correo: str, fecha: str, fn) -> Any:
    with _LOCK:
        todo = _leer()
        p = todo.setdefault(correo.strip().lower(), {})
        d = p.setdefault(fecha, {"ses": [], "acts": []})
        r = fn(d)
        _guardar(todo)
        return r


def conectar(correo: str, fecha: str, hora: str) -> None:
    def f(d):
        if d["ses"] and d["ses"][-1].get("b") is None:
            return                                                   # ya estaba conectado
        d["ses"].append({"a": hora, "b": None})
    _con_dia(correo, fecha, f)


def salir(correo: str, fecha: str, hora: str) -> None:
    def f(d):
        if d["ses"] and d["ses"][-1].get("b") is None:
            d["ses"][-1]["b"] = hora
    _con_dia(correo, fecha, f)


def actividad(correo: str, fecha: str, tipo: str, ref: str, ini: str, fin: str, comentario: str, creada: str) -> Dict[str, Any]:
    a = {"id": uuid.uuid4().hex[:10], "tipo": tipo, "ref": ref, "ini": ini, "fin": fin, "com": comentario, "creada": creada}
    _con_dia(correo, fecha, lambda d: d["acts"].append(a))
    return a


def borrar(correo: str, fecha: str, ident: str) -> bool:
    def f(d):
        n = len(d["acts"])
        d["acts"] = [a for a in d["acts"] if a.get("id") != ident]
        return len(d["acts"]) < n
    return bool(_con_dia(correo, fecha, f))


def minutos_en(ses: List[Dict[str, Any]], tope: Optional[str]) -> int:
    """Minutos conectados del día; una conexión abierta cuenta hasta `tope` (la hora actual)."""
    t = 0
    for s in ses:
        b = s.get("b") or tope
        if b:
            t += max(0, a_min(b) - a_min(s["a"]))
    return t
