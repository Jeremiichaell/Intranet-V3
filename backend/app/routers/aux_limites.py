"""
Alertas de tiempo de Auxiliares para el supervisor (parche 18.25).

  GET /api/auxiliares/avisos   quién de las campañas que puede ver ya rebasó su Comida (60 min) o su Personal (15 min): los que siguen pasados, los que
                               regresaron hace menos de una hora y los de ayer. Alimenta la campana del dash. Solo Supervisor de la campaña y Dirección (el servidor lo valida).
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Request

from app.access.profiles import Perfil
from app.auxiliares import limites
from app.notify import asistencia as nasis
from app.routers.vacaciones import _campanas_visibles

log = logging.getLogger("auxiliares.limites")
router = APIRouter(tags=["auxiliares"])


@router.get("/api/auxiliares/avisos")
def avisos(request: Request) -> Dict[str, Any]:
    s = request.session
    if "correo" not in s:
        raise HTTPException(401, "Sin sesión iniciada.")
    if s.get("perfil") not in (Perfil.SUPERVISOR.value, Perfil.DIRECCION.value):
        raise HTTPException(403, "Tu perfil no recibe estos avisos.")
    visibles = set(_campanas_visibles(s))
    out = []
    hoy, ayer = limites.excesos_hoy(), limites.excesos_ayer()
    for camp in sorted(set(hoy) | set(ayer)):
        if camp in visibles:
            lst = hoy.get(camp, []) + ayer.get(camp, [])                    # lo de hoy primero, luego lo de ayer
            out.append({"campana": camp, "nombre": nasis._camp_nombre(camp), "excesos": lst, "ahora": sum(1 for x in lst if x["abierta"])})
    r = {"campanas": out, "total_ahora": sum(c["ahora"] for c in out), "limites": limites.para_pantalla()}
    return r
