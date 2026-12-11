"""Home office programado por el supervisor (parche 18.28).

Regla: el supervisor (o Dirección) programa qué agentes trabajan en Home office y qué días, de preferencia con un día de anticipación. En Auxiliares:
  - Si hoy está programado, el agente entra directo a Home office: el autenticador le pide su foto y su ubicación y continúa (ya no elige).
  - Si hoy NO está programado, el agente no puede entrar como Home office: tiene que checar en el biométrico físico de la oficina y entrar como Site.
AUXILIARES_HOME_PROGRAMADO=0 apaga la regla (Home vuelve a ser libre, como hasta el parche 18.27).

Dónde se guarda: un archivo por campaña junto al de Asistencia (data/asistencia/<campaña>.home.json), con candado y escritura atómica. Sin tablas ni SQL.
    {"version": n, "dias": {"2026-11-25": {"90391": {"n": "Nombre", "por": "quién", "en": "2026-11-24T18:00:00+00:00"}}}}
Solo se guardan hoy y días futuros; lo pasado se limpia al escribir.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
import re
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.asistencia import parser, store
from app.checadas import mapping

TZ = ZoneInfo("America/Mexico_City")
MAX_DIAS_RANGO = 31
MAX_AGENTES = 300
MAX_ADELANTE_DIAS = 180


def activo() -> bool:
    return os.environ.get("AUXILIARES_HOME_PROGRAMADO", "1") != "0"


def hoy_local() -> dt.date:
    return dt.datetime.now(TZ).date()


def _ruta(camp: str) -> str:
    return store._path(camp, "home.json")


@contextlib.contextmanager
def _candado(camp: str):
    with open(store._path(camp, "home.lock"), "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def _cargar(camp: str) -> Dict[str, Any]:
    try:
        with open(_ruta(camp), "r", encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("dias", {})
        d.setdefault("version", 0)
        return d
    except (FileNotFoundError, ValueError):
        return {"version": 0, "dias": {}}


def _guardar(camp: str, d: Dict[str, Any], hoy: dt.date) -> None:
    d["version"] = int(d.get("version") or 0) + 1
    d["dias"] = {f: v for f, v in d["dias"].items() if f >= hoy.isoformat() and v}
    store._atomic_write(_ruta(camp), json.dumps(d, ensure_ascii=False))


def _clave(nombre: str) -> tuple:
    from app.guardias import agentes
    return tuple(sorted(agentes._tokens(nombre)))


def _resuelve(camp: str, nombres: List[str], ds: Optional[Dict[str, Any]], plantilla: Dict[str, Dict[str, str]]) -> Dict[str, str]:
    """{núm: nombre} de los agentes elegidos. ValueError si de alguno no se conoce el No. de empleado (Auxiliares identifica a la gente por número)."""
    por_nombre = {_clave(p["nombre"]): n for n, p in plantilla.items()}
    for a in (ds or {}).get("agents", []):
        num = mapping.clean_num(a.get("num"))
        if num:
            por_nombre.setdefault(_clave(a.get("name")), num)
    out: Dict[str, str] = {}
    faltan = []
    for nom in nombres:
        nom = re.sub(r"\s+", " ", str(nom or "")).strip()
        if not nom:
            continue
        num = por_nombre.get(_clave(nom)) or (nom if nom.isdigit() and nom in plantilla else None)
        if not num:
            faltan.append(nom)
        else:
            out[num] = (plantilla.get(num) or {}).get("nombre") or nom
    if faltan:
        raise ValueError("No encontré el No. de empleado de " + ", ".join(faltan[:3]) + ("…" if len(faltan) > 3 else "") + ". Debe estar dado de alta en el Equipo de la campaña.")
    if not out:
        raise ValueError("Elige al menos un agente.")
    return out


MAX_ATRAS_EXT = 14                                             # parche 19.1.1: la jornada extemporánea se puede registrar hasta 14 días atrás (corregir lo que ya pasó)


def _rango(desde: str, hasta: str, hoy: dt.date, atras: int = 0) -> List[str]:
    try:
        a, b = dt.date.fromisoformat(desde), dt.date.fromisoformat(hasta or desde)
    except (TypeError, ValueError):
        raise ValueError("Fecha inválida (usa AAAA-MM-DD).")
    if b < a:
        raise ValueError("La fecha final no puede ser anterior a la inicial.")
    if (b - a).days + 1 > MAX_DIAS_RANGO:
        raise ValueError(f"Programa hasta {MAX_DIAS_RANGO} días a la vez.")
    if a < hoy - dt.timedelta(days=atras):
        raise ValueError("Solo se programa de hoy en adelante." if not atras else f"Solo se puede registrar hasta {atras} días atrás.")
    if b > hoy + dt.timedelta(days=MAX_ADELANTE_DIAS):
        raise ValueError("Esa fecha queda demasiado lejos.")
    return [(a + dt.timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


def programar(camp: str, who: str, nombres: List[str], desde: str, hasta: Optional[str], quitar: bool, ds: Optional[Dict[str, Any]],
              plantilla: Dict[str, Dict[str, str]], hoy: Optional[dt.date] = None) -> Dict[str, Any]:
    """Programa (o quita) Home office para esos agentes en el rango. Devuelve {cambios, agentes, dias}."""
    hoy = hoy or hoy_local()
    if len(nombres) > MAX_AGENTES:
        raise ValueError("Demasiados agentes en una sola captura.")
    dias = _rango(desde, hasta or desde, hoy)
    nums = _resuelve(camp, nombres, ds, plantilla)
    cambios = 0
    with _candado(camp):
        d = _cargar(camp)
        for f in dias:
            dia = d["dias"].setdefault(f, {})
            for num, nom in nums.items():
                if quitar:
                    if dia.pop(num, None) is not None:
                        cambios += 1
                elif num not in dia:
                    dia[num] = {"n": nom, "por": who, "en": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
                    cambios += 1
        if cambios:
            _guardar(camp, d, hoy)
    if cambios:
        store.log_event(camp, who, "home-quitar" if quitar else "home-programar", {"agentes": list(nums.values())[:10], "n_agentes": len(nums), "desde": dias[0], "hasta": dias[-1]})
    return {"cambios": cambios, "agentes": len(nums), "dias": len(dias)}


def programado(camp: str, num: str, fecha: Optional[str] = None) -> bool:
    fecha = fecha or hoy_local().isoformat()
    return mapping.clean_num(num) in (_cargar(camp)["dias"].get(fecha) or {})


def proximos(camp: str, num: str, dias: int = 7, hoy: Optional[dt.date] = None) -> List[str]:
    """Fechas (de hoy en adelante, hasta `dias` días) que tiene programadas."""
    hoy = hoy or hoy_local()
    n = mapping.clean_num(num)
    lim = (hoy + dt.timedelta(days=dias)).isoformat()
    return sorted(f for f, v in _cargar(camp)["dias"].items() if hoy.isoformat() <= f <= lim and n in v)


def lista(camp: str, hoy: Optional[dt.date] = None) -> Dict[str, Any]:
    """{fecha: [{num, nombre, por}]} de hoy en adelante, para el panel del supervisor."""
    hoy = hoy or hoy_local()
    out: Dict[str, List[Dict[str, str]]] = {}
    for f, v in sorted(_cargar(camp)["dias"].items()):
        if f >= hoy.isoformat() and v:
            out[f] = [{"num": n, "nombre": x.get("n") or n, "por": x.get("por") or ""} for n, x in sorted(v.items(), key=lambda kv: (kv[1].get("n") or kv[0]))]
    return {"dias": out, "version": _cargar(camp).get("version", 0)}
