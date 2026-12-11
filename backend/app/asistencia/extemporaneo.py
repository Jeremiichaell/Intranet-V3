"""Horario extemporáneo de los agentes (parche 19.0.7): el supervisor o Dirección programa a un agente un horario fuera de su jornada habitual (ej. entra a las 22:00).

Se programa de hoy en adelante (y, desde el 19.1.1, hasta 14 días atrás para corregir lo ya ocurrido), incluso el mismo día (aunque el día ya traiga una falta injustificada): al programarlo se quita esa FI para que el día no cuente como falta.
Solo es una constancia: el detalle del día menciona el horario y, si cae entre las 20:00 y las 06:00, el pago de horas nocturnas. No cambia retardos ni extras.

Dónde se guarda: un archivo por campaña junto al de Asistencia (<campaña>.ext.json), con candado y escritura atómica. Se conserva el histórico para poder ver días pasados.
    {"version": n, "dias": {"2026-12-08": {"90391": {"n": "Nombre", "ini": "22:00", "fin": "23:59", "por": "quién", "en": "..."}}}}
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import re
from typing import Any, Dict, List, Optional

from app.asistencia import home, parser, store
from app.checadas import mapping

_HORA = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _ruta(camp: str) -> str:
    return store._path(camp, "ext.json")


@contextlib.contextmanager
def _candado(camp: str):
    with open(store._path(camp, "ext.lock"), "a+") as lf:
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


def _min(h: str) -> int:
    return int(h[:2]) * 60 + int(h[3:5])


def minutos_nocturnos(ini: int, fin: int) -> int:
    """Minutos entre las 20:00 y las 06:00 dentro de [ini, fin); si fin <= ini, el horario termina al día siguiente."""
    if fin <= ini:                                                  # horario de madrugada (ej. 22:00–06:00): termina al día siguiente
        fin += 1440
    ov = lambda a, b: max(0, min(fin, b) - max(ini, a))
    return ov(0, 360) + ov(1200, 1800)


def programar(camp: str, who: str, nombres: List[str], desde: str, hasta: Optional[str], ini: str, fin: str, quitar: bool, ds: Optional[Dict[str, Any]],
              plantilla: Dict[str, Dict[str, str]], hoy: Optional[dt.date] = None, modo: str = "presencial") -> Dict[str, Any]:
    """Programa (o quita) el horario extemporáneo de esos agentes en el rango. Devuelve {cambios, agentes, dias, fi_quitadas}."""
    hoy = hoy or home.hoy_local()
    if len(nombres) > home.MAX_AGENTES:
        raise ValueError("Demasiados agentes en una sola captura.")
    if not quitar and not (_HORA.match(ini or "") and _HORA.match(fin or "") and _min(fin) != _min(ini)):
        raise ValueError("Escribe la hora de inicio y la de fin (si termina de madrugada, se toma como el día siguiente).")
    modo = "home" if modo == "home" else "presencial"            # presencial: la asistencia sale del checador; home: de su conexión en el dash
    dias = home._rango(desde, hasta or desde, hoy, home.MAX_ATRAS_EXT)
    nums = home._resuelve(camp, nombres, ds, plantilla)
    cambios = 0
    with _candado(camp):
        d = _cargar(camp)
        for f in dias:
            dia = d["dias"].setdefault(f, {})
            for num, nom in nums.items():
                if quitar:
                    if dia.pop(num, None) is not None:
                        cambios += 1
                else:
                    nuevo = {"n": nom, "ini": ini, "fin": fin, "modo": modo, "por": who, "en": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
                    ant = dia.get(num)
                    if not ant or (ant.get("ini"), ant.get("fin"), ant.get("modo") or "presencial") != (ini, fin, modo):
                        dia[num] = nuevo
                        cambios += 1
        d["dias"] = {f: v for f, v in d["dias"].items() if v}
        if cambios:
            d["version"] = int(d.get("version") or 0) + 1
            store._atomic_write(_ruta(camp), json.dumps(d, ensure_ascii=False))
    fi = 0
    if not quitar:                                              # el día ya traía una falta injustificada capturada: con un horario extemporáneo programado ya no corresponde
        por_num = {mapping.clean_num(a.get("num")): a for a in (ds or {}).get("agents", []) if a.get("num")}
        por_nom = {parser.norm_name(a["name"]): a for a in (ds or {}).get("agents", [])}
        for num, nom in nums.items():
            a = por_num.get(num) or por_nom.get(parser.norm_name(nom))
            if not a:
                continue
            for f in dias:
                if (a.get("days") or {}).get(f) == "FI":
                    store.apply_incidencia(camp, who, [a["name"]], f, f, None)
                    fi += 1
    if cambios:
        store.log_event(camp, who, "ext-quitar" if quitar else "ext-programar", {"agentes": list(nums.values())[:10], "n_agentes": len(nums), "desde": dias[0], "hasta": dias[-1], "ini": ini, "fin": fin, "fi_quitadas": fi})
    return {"cambios": cambios, "agentes": len(nums), "dias": len(dias), "fi_quitadas": fi}


def dias_de(camp: str, desde: str, nums: Dict[str, str]) -> Dict[tuple, Dict[str, Any]]:
    """{(num, fecha): {ini, fin, noct}} de `desde` en adelante para los agentes de `nums`."""
    out: Dict[tuple, Dict[str, Any]] = {}
    for f, v in (_cargar(camp)["dias"]).items():
        if f < desde:
            continue
        for num, x in v.items():
            if num in nums:
                out[(num, f)] = {"ini": x["ini"], "fin": x["fin"], "modo": x.get("modo") or "presencial", "noct": minutos_nocturnos(_min(x["ini"]), _min(x["fin"]))}
    return out
