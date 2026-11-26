"""
Casa u oficina (3-nov-2026, idea de Jeremy): al iniciar sesión el agente dice si hoy trabaja en casa o en la oficina.

  - CASA: el flujo de siempre (foto y ubicación en la entrada y la salida, verificaciones aleatorias).
  - OFICINA: sin foto ni verificaciones; su asistencia sale del checador (biométrico). El candado: para poder elegir «oficina» el sistema primero
    tiene que ver su checada de hoy. Si todavía no está, la elección queda «pendiente» (y se pide al checador el día completo) hasta que aparezca.
  - Una vez confirmada la oficina no se puede registrar entrada con foto ese día, y quien ya registró entrada desde casa no puede cambiar a oficina.

No se guarda nada sensible ni se toca la base de datos: un archivo JSON en la carpeta de datos con {"No. de Empleado|AAAA-MM-DD": {"m", "t", "chk"}}
(m = casa | oficina | pend; chk = minuto de la checada confirmada). Nada de esto bloquea ni sanciona: lo que no cuadre queda «por revisar» para el supervisor.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import tempfile
from typing import Any, Dict, Optional, Set

from app.asistencia import store as astore
from app.checadas import store as cstore
from app.guardias import store

CASA, OFICINA, PEND = "casa", "oficina", "pend"


def _campana() -> str:
    return os.environ.get("GUARDIA_CAMPANA", "conekta")


def _ruta() -> str:
    return os.path.join(astore.data_dir(), "guardia_modalidad.json")


def _leer() -> Dict[str, Dict[str, Any]]:
    try:
        with open(_ruta(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _guardar(d: Dict[str, Dict[str, Any]]) -> None:
    claves = sorted(d, key=lambda k: k.split("|", 1)[1])[-4000:]            # no crece sin límite
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(_ruta()), prefix=".tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({k: d[k] for k in claves}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, _ruta())
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _hoy(now: Optional[dt.datetime] = None) -> str:
    return store.local(now or store.ahora()).date().isoformat()


def _hhmm(m: Optional[int]) -> Optional[str]:
    return None if m is None else f"{m // 60:02d}:{m % 60:02d}"


def checada(num: str, fecha: str) -> Optional[int]:
    """Primera checada (minutos) de esa persona ese día en el biométrico, de lo que trajo la última sincronización; None si no hay."""
    try:
        c = cstore.load_cache(_campana()) or {}
    except Exception:                                                         # noqa: BLE001
        return None
    ps = ((c.get("finde") or {}).get(fecha) or {}).get("p") or {}
    if ps.get(num):
        return ps[num][0]
    hoy = c.get("hoy") or {}
    if hoy.get("fecha") == fecha and (hoy.get("p") or {}).get(num):
        return hoy["p"][num][0]
    e = ((c.get("days") or {}).get(num) or {}).get(fecha, {}).get("e")
    return e if isinstance(e, int) else None


def de_dia(num: str, fecha: str) -> Optional[str]:
    v = _leer().get(f"{num}|{fecha}")
    return v.get("m") if v else None


def es_oficina(num: str, fecha: str) -> bool:
    return de_dia(num, fecha) == OFICINA


def estado(num: str, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Lo que ve el agente hoy: {valor: None|casa|oficina|pendiente, hora: checada confirmada}. Si estaba pendiente y la checada ya apareció, la confirma."""
    now = now or store.ahora()
    fecha = _hoy(now)
    with astore._lock("guardia_modalidad"):
        d = _leer()
        v = d.get(f"{num}|{fecha}")
        if v and v.get("m") == PEND:
            chk = checada(num, fecha)
            if chk is not None and not store.del_dia(num, now):
                v = d[f"{num}|{fecha}"] = {"m": OFICINA, "t": now.isoformat(timespec="seconds"), "chk": chk}
                _guardar(d)
    if not v:
        return {"valor": None, "hora": None}
    return {"valor": "pendiente" if v["m"] == PEND else v["m"], "hora": _hhmm(v.get("chk"))}


def elegir(num: str, modo: str, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Registra lo que dijo el agente. Lanza store.Conflicto si no procede."""
    now = now or store.ahora()
    fecha = _hoy(now)
    if modo not in (CASA, OFICINA):
        raise store.Conflicto("Elige si hoy trabajas en casa o en la oficina.")
    with astore._lock("guardia_modalidad"):
        d = _leer()
        k = f"{num}|{fecha}"
        previo = (d.get(k) or {}).get("m")
        con_entrada = bool(store.del_dia(num, now))
        if modo == CASA:
            if previo == OFICINA:
                raise store.Conflicto("Hoy ya confirmaste tu presencia en la oficina: tu asistencia sale del checador. Si fue un error, avisa a tu supervisor.")
            d[k] = {"m": CASA, "t": now.isoformat(timespec="seconds")}
        else:
            if con_entrada:
                raise store.Conflicto("Hoy ya registraste tu entrada desde casa. Si estás en la oficina, avisa a tu supervisor.")
            chk = checada(num, fecha)
            d[k] = {"m": OFICINA, "t": now.isoformat(timespec="seconds"), "chk": chk} if chk is not None else {"m": PEND, "t": now.isoformat(timespec="seconds")}
        _guardar(d)
    return estado(num, now)


def fechas_pendientes(desde: str) -> Set[str]:
    """Días con una elección de oficina todavía sin checada: el sincronizador debe traer las checadas crudas de ese día (aunque sea fin de semana sin GP)."""
    return {k.split("|", 1)[1] for k, v in _leer().items() if v.get("m") == PEND and k.split("|", 1)[1] >= desde}


def oficina_de(fecha: str) -> Set[str]:
    """No. de Empleado que confirmaron oficina ese día."""
    return {k.split("|", 1)[0] for k, v in _leer().items() if v.get("m") == OFICINA and k.endswith("|" + fecha)}
