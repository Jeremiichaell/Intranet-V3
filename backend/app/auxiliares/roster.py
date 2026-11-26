"""Plantilla de la campaña para Auxiliares: quién es del equipo y cuál es su turno (hoja Agentes de la bitácora, vía period_data.json)."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from app.guardias import agentes

TURNO_POR_OMISION = "09:00–18:00"


def _datos() -> Dict[str, Any]:
    ruta = os.environ.get("PERIOD_DATA_PATH") or "/opt/dashboard-inovitz/backend/data/period_data.json"
    try:
        from app.campanas import conekta                    # con las ediciones y bajas hechas desde Equipo encima
        return conekta.cargar_json(ruta)
    except (FileNotFoundError, ValueError, OSError):
        return {}


def plantilla(campana: Optional[str] = None) -> Dict[str, Dict[str, str]]:
    """{num: {nombre, tu}} de quienes tienen horario capturado y son del equipo operativo (no líder de proyecto ni supervisor).
    Con el slug de una campaña dada de alta desde el dashboard («Nueva campaña») devuelve sus agentes, con el turno de su layout."""
    if campana:
        try:
            from app.campanas import store as camp
            if campana in camp.definidas():
                return {str(p["emp"]): {"nombre": str(p.get("cn") or p.get("dn")).strip(),
                                        "tu": f"{p['ent']}–{p['sal']}" if p.get("ent") and p.get("sal") else TURNO_POR_OMISION} for p in camp.agentes_de(campana)}
        except Exception:                                                     # noqa: BLE001
            return {}
    out: Dict[str, Dict[str, str]] = {}
    for h in _datos().get("agentes_horarios") or []:
        num = agentes.limpia_num(h.get("num"))
        nombre = str(h.get("nombre") or "").strip()
        if not num or not nombre or not agentes.es_elegible(nombre):
            continue
        e, s = h.get("entrada"), h.get("salida")
        out[num] = {"nombre": nombre, "tu": f"{e}–{s}" if e and s else TURNO_POR_OMISION}
    try:                                                                      # altas del dashboard que la actualización cada hora todavía no pone en period_data.json
        from app.bitacora import db, overlay
        if db.activo():
            for a in overlay.altas_vigentes():
                num = agentes.limpia_num(a.get("emp"))
                if num and num not in out and agentes.es_elegible(a.get("dn")):
                    out[num] = {"nombre": str(a.get("cn") or a.get("dn")).strip(), "tu": f"{a['ent']}–{a['sal']}" if a.get("ent") and a.get("sal") else TURNO_POR_OMISION}
    except Exception:                                                         # noqa: BLE001
        pass
    return out


def nombre_de(num: str) -> str:
    n = agentes.limpia_num(num)
    return (plantilla().get(n) or {}).get("nombre") or (agentes.vigentes().get(n) or {}).get("nombre") or ""


_PARTICULAS = {"de", "del", "la", "las", "los", "san", "santa", "y", "da", "di", "mc", "van", "von"}


def primer_nombre(nombre: str) -> str:
    """Primer nombre de pila de un nombre de la bitácora, que va como «apellido paterno, materno, nombres» sin comas (acepta apellidos compuestos: «Santa Rosa Castro David» -> David)."""
    t = str(nombre or "").split()
    if len(t) <= 1:
        return " ".join(t)
    if len(t) == 2:
        return t[1]
    i = 0
    for _ in range(2):                                                       # paterno y materno
        while i < len(t) - 1 and t[i].lower() in _PARTICULAS:
            i += 1
        i += 1
    return t[min(i, len(t) - 1)]
