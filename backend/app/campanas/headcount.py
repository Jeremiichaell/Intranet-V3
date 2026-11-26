"""Headcount (parche 18.27): todo el personal de todas las campañas en una sola lista, para Dirección.

Una fila por persona y campaña: nombre, No. de empleado, rol (Agente, Team Leader, Supervisor o Administrativo), horario de entrada y salida y su comida.
Salen las campañas dadas de alta desde el dashboard, Conekta (hoja Agentes de la bitácora) y el personal de Liderazgo y administración (sus líderes de Conekta
y las altas manuales sin campaña fija). Sin las bajas. Quien cubre dos campañas sale en cada una."""
from __future__ import annotations

from typing import Any, Dict, List

from app.campanas import conekta as cnk
from app.campanas import store

ADMIN = "administracion"                                  # filas de Liderazgo y administración sin campaña fija
ORDEN_ROL = {"supervisor": 0, "team_leader": 1, "agente": 2, "administrativo": 3}


def _fila(slug: str, nombre_camp: str, p: Dict[str, Any], rol: str) -> Dict[str, Any]:
    return {"campana": slug, "campana_nombre": nombre_camp, "emp": str(p.get("emp") or ""), "nombre": str(p.get("dn") or p.get("cn") or "").strip(), "rol": rol,
            "puesto": p.get("puesto") if rol == "administrativo" else None, "ent": p.get("ent") or None, "sal": p.get("sal") or None,
            "ci": p.get("ci") or None, "cf": p.get("cf") or None}


def _vigente(p: Dict[str, Any]) -> bool:
    b = p.get("baja")
    return not b or bool(b.get("futura"))


def filas() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    base = store.campana_base()
    nombres = {k: (v.get("nombre") or k) for k, v in store.definidas().items()}
    for slug in sorted(store.definidas()):                                       # campañas nuevas: su layout, sin bajas
        for p in store.personal(slug):
            out.append(_fila(slug, nombres[slug], p, p.get("rol") or "agente"))
    try:                                                                         # Conekta: los agentes de la hoja Agentes
        for p in cnk.personal():
            if _vigente(p) and (p.get("rol") or "agente") == "agente":
                out.append(_fila(base, "Conekta", p, "agente"))
    except Exception:                                                            # noqa: BLE001  (sin la hoja, el resto sigue saliendo)
        pass
    vistos_conekta = {r["emp"] for r in out if r["campana"] == base}
    for p in store.lideres():                                                    # Liderazgo: líderes de Conekta y altas manuales (los de campañas nuevas ya salieron arriba)
        k = str(p["emp"])
        for c in p.get("campanas") or []:
            if c.get("slug") == base and k not in vistos_conekta:
                out.append(_fila(base, "Conekta", p, c.get("rol") or p.get("rol") or "team_leader"))
        if not (p.get("campanas") or []):
            out.append(_fila(ADMIN, "Administración", p, p.get("rol") or "administrativo"))
    out.sort(key=lambda r: (r["campana_nombre"].lower(), ORDEN_ROL.get(r["rol"], 9), r["nombre"].lower()))
    return out
