"""Almacén del modo operativo: un JSON por servidor con {correo: {AAAA-MM-DD: {"ses": [{"a": "HH:MM", "b": "HH:MM"|None}], "acts": [...]}}}.

Una persona, un día: las conexiones (ses) y las actividades (acts) con tipo, referencia opcional, inicio, fin y comentario.
La hora sale de la misma fuente que Auxiliares (hora de Ciudad de México), así que se puede fijar en pruebas.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from typing import Any, Dict, List, Optional

from app.asistencia import store as _asist
from app.auxiliares import store as _ax

TIPOS = ["Operativa", "Administrativa"]
SUGERENCIAS_ADMIN = ["Presentación", "Reporte", "Gestión de equipo", "Tareas administrativas", "Otro"]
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


def conectar(correo: str, fecha: str, hora: str, ev: Optional[Dict[str, Any]] = None) -> None:
    def f(d):
        if d["ses"] and d["ses"][-1].get("b") is None:
            return                                                   # ya estaba conectado
        s = {"a": hora, "b": None}
        if ev:
            s["ev_a"] = ev
        d["ses"].append(s)
    _con_dia(correo, fecha, f)


def salir(correo: str, fecha: str, hora: str, ev: Optional[Dict[str, Any]] = None) -> None:
    def f(d):
        if d["ses"] and d["ses"][-1].get("b") is None:
            d["ses"][-1]["b"] = hora
            if ev:
                d["ses"][-1]["ev_b"] = ev
    _con_dia(correo, fecha, f)


# ------------------------------------------------------------------ evidencia: foto y ubicación al conectarse y al salir
def evidencia_activa() -> bool:
    """Conectarse y salir piden foto y ubicación (como el Home office de los agentes). OPERATIVO_EVIDENCIA=0 lo apaga."""
    return os.environ.get("OPERATIVO_EVIDENCIA", "1") != "0"


def _dir_fotos() -> str:
    d = os.path.join(os.path.dirname(_ruta()), "operativo_fotos")
    os.makedirs(d, exist_ok=True)
    return d


def guardar_foto(correo: str, fecha: str, hora: str, cual: str, raw: bytes) -> str:
    carpeta = hashlib.sha1(correo.strip().lower().encode()).hexdigest()[:12]
    rel = "%s/%s_%s_%s.jpg" % (carpeta, fecha, hora.replace(":", ""), cual)
    ruta = os.path.join(_dir_fotos(), rel)
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "wb") as f:
        f.write(raw)
    return rel


def leer_foto(rel: str) -> Optional[bytes]:
    base = os.path.realpath(_dir_fotos())
    ruta = os.path.realpath(os.path.join(base, rel))
    if not ruta.startswith(base + os.sep) or not os.path.isfile(ruta):
        return None
    with open(ruta, "rb") as f:
        return f.read()


def actividad(correo: str, fecha: str, tipo: str, ref: str, desc: str, ini: str, fin: str, comentario: str, creada: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    a = {"id": uuid.uuid4().hex[:10], "tipo": tipo, "ref": ref, "desc": desc, "ini": ini, "fin": fin, "com": comentario, "creada": creada}
    if extra:
        a.update(extra)                                       # estatus y tipo de contacto cuando es una factura tipificada (Mesa de Facturación)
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


# ------------------------------------------------------------------ home programado (Dirección programa, el supervisor lo ve)
PROG = "__prog__"           # {fecha: {correo: {"tipo": "dia"|"horas", "ini": "HH:MM"|"", "fin": "HH:MM"|"", "por": quién, "en": cuándo}}}
MAX_DIAS_RANGO = 31
MAX_ATRAS_EXT = 14          # la jornada extemporánea se puede registrar hasta 14 días atrás


def programar(correos: List[str], fechas: List[str], tipo: str, ini: str, fin: str, por: str, en: str, modo: str = "") -> int:
    n = 0
    with _LOCK:
        todo = _leer()
        p = todo.setdefault(PROG, {})
        for f in fechas:
            for c in correos:
                c = c.strip().lower()
                nuevo = {"tipo": tipo, "ini": ini, "fin": fin, "por": por, "en": en}
                if tipo == "ext":
                    nuevo["modo"] = "home" if modo == "home" else "presencial"
                if (p.setdefault(f, {})).get(c) != nuevo:
                    p[f][c] = nuevo
                    n += 1
        _guardar(todo)
    return n


def quitar_prog(correo: str, fecha: str) -> bool:
    with _LOCK:
        todo = _leer()
        d = (todo.get(PROG) or {}).get(fecha) or {}
        if d.pop(correo.strip().lower(), None) is None:
            return False
        if not d:
            todo[PROG].pop(fecha, None)
        _guardar(todo)
        return True


def prog_de(correo: str, fecha: str) -> Optional[Dict[str, Any]]:
    return ((_leer().get(PROG) or {}).get(fecha) or {}).get(correo.strip().lower())


def prog_dia(fecha: str) -> Dict[str, Dict[str, Any]]:
    return dict((_leer().get(PROG) or {}).get(fecha) or {})


def prog_proximos(correo: str, desde: str, dias: int = 14) -> List[Dict[str, Any]]:
    c = correo.strip().lower()
    out = []
    for f, v in sorted((_leer().get(PROG) or {}).items()):
        if f >= desde and c in v:
            out.append({"fecha": f, **v[c]})
    return out[:dias]


def _traslape(ses: List[Dict[str, Any]], a: int, b: int, ahora: int) -> int:
    t = 0
    for s in ses:
        x, y = a_min(s["a"]), a_min(s["b"]) if s.get("b") else ahora
        t += max(0, min(y, b) - max(x, a))
    return t


def resultado(prog: Optional[Dict[str, Any]], ses: List[Dict[str, Any]], fecha: str, hoy: str, ahora_hhmm: str) -> Dict[str, Any]:
    """Programado contra real. Estados: sin_programar, pendiente, en_curso, cumplio, mas, menos, no_se_conecto."""
    ahora = a_min(ahora_hhmm)
    total = minutos_en(ses, ahora_hhmm if fecha == hoy else "23:59")
    if not prog:
        return {"estado": "sin_programar", "programado": 0, "real": total, "extra": 0}
    if prog["tipo"] == "dia" or (prog["tipo"] == "ext" and a_min(prog["fin"]) < a_min(prog["ini"])):         # «todo el día» y el horario extemporáneo de madrugada (22:00–06:00, cruza la medianoche): se mide solo que se conecte
        est = "cumplio" if total > 0 else ("pendiente" if fecha >= hoy else "no_se_conecto")
        return {"estado": est, "programado": 0, "real": total, "extra": 0}
    a, b = a_min(prog["ini"]), a_min(prog["fin"])
    prog_min = b - a
    dentro = _traslape(ses, a, b, ahora if fecha == hoy else 1439)
    extra = max(0, total - dentro)
    if fecha > hoy or (fecha == hoy and ahora < a and total == 0):
        est = "pendiente"
    elif dentro == 0 and (fecha < hoy or ahora >= b):
        est = "no_se_conecto"
    elif fecha == hoy and ahora < b:
        est = "en_curso"
    elif dentro >= prog_min - 5:
        est = "mas" if extra >= 10 else "cumplio"
    else:
        est = "menos"
    return {"estado": est, "programado": prog_min, "real": dentro, "extra": extra}


def registros() -> Dict[str, Dict[str, Any]]:
    """{correo: {fecha: {"ses": [...], "acts": [...]}}} de todos los supervisores (sin la programación)."""
    return {c: d for c, d in _leer().items() if c != PROG}


def prog_desde(desde: str) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """{fecha: {correo: programación}} de `desde` en adelante."""
    return {f: v for f, v in sorted((_leer().get(PROG) or {}).items()) if f >= desde and v}


def regla_activa() -> bool:
    """El supervisor solo se conecta si Dirección le programó home ese día (OPERATIVO_HOME_PROGRAMADO=0 la apaga)."""
    return os.environ.get("OPERATIVO_HOME_PROGRAMADO", "1") != "0"
