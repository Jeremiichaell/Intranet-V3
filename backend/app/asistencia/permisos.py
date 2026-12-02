"""
Quién puede MODIFICAR la asistencia de una campaña (29-oct-2026, regla de Jeremy).

Antes cualquier Supervisor del directorio de accesos podía cambiar incidencias en cualquier campaña. Ahora solo puede quien aparece como líder o
supervisor de ESA campaña (Rodrigo Contreras en Conekta, Daniel Rivera en Getnet); Dirección puede en todas. Los demás supervisores siguen viendo el
dashboard, pero no cambian nada de esa campaña. Aplica a incidencias, asistencia puesta a mano, guardias (horario y corrección de horas), autorizar horas
extra, cargar archivos y descargar el histórico.

De dónde sale la lista de supervisores de una campaña (se suman las tres fuentes):
  1. La hoja Agentes de la bitácora: las personas activas cuya columna de puesto (Puesto, Rol, Cargo, Tipo de puesto o Perfil) diga líder o supervisor
     (period_data.json → agentes_numeros[].rol; lo llena el pipeline).
  2. La variable ASISTENCIA_SUPERVISORES_<CAMPAÑA> (por ejemplo ASISTENCIA_SUPERVISORES_CONEKTA="rodrigo.contreras@grupocsi.com, Rodrigo Contreras"):
     nombres o correos separados por coma.
  3. Respaldo (solo si las dos anteriores no dieron a nadie): la lista fija SUPERVISORES_BASE de abajo, que son las personas que Jeremy nombró.
La persona se reconoce por correo o por nombre (sin acentos, sin importar el orden: basta con que las palabras del nombre más corto, mínimo dos, estén en
el otro). Para la sesión se usan el nombre que trae Microsoft y el del directorio de accesos.
ASISTENCIA_RESTRINGIR_SUPERVISOR=off apaga la regla (todos los supervisores pueden, como antes).
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from app.guardias.agentes import _tokens

# Respaldo mientras la hoja Agentes no marque quién supervisa cada campaña (correo y nombre).
SUPERVISORES_BASE: Dict[str, List[str]] = {
    "conekta": ["rodrigo.contreras@grupocsi.com", "Rodrigo Israel Contreras Bazán"],
    "getnet": ["daniel.rivera@grupocsi.com", "Daniel Rivera Molina"],
}
PALABRAS_ROL = ("lider", "leader", "supervisor")           # «Team Leader» en inglés también cuenta (18.12: antes solo «líder» y «supervisor»)


def activa() -> bool:
    return os.environ.get("ASISTENCIA_RESTRINGIR_SUPERVISOR", "").strip().lower() != "off"


def _mismo_nombre(a: str, b: str) -> bool:
    ta, tb = set(_tokens(a)), set(_tokens(b))
    if not ta or not tb:
        return False
    corto, largo = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return len(corto) >= 2 and corto <= largo


def _de_la_hoja() -> List[str]:
    try:
        path = os.environ.get("PERIOD_DATA_PATH") or "/opt/dashboard-inovitz/backend/data/period_data.json"
        from app.campanas import conekta                    # con las ediciones y bajas hechas desde Equipo encima
        data = conekta.cargar_json(path)
    except (FileNotFoundError, ValueError, OSError):
        return []
    out = []
    for a in data.get("agentes_numeros") or []:
        rol = " ".join(_tokens(a.get("rol")))
        if a.get("activo", True) and a.get("nombre") and any(p in rol for p in PALABRAS_ROL):
            out.append(str(a["nombre"]))
    return out


def retirado_en_hoja(nombre: str, inactivos: bool = True) -> bool:
    """True si la hoja Agentes ya NO lo tiene como líder o supervisor: aparece inactivo, o con un puesto que no dice líder, team leader ni supervisor.
    Así quitarlo en la hoja también lo quita de la lista de respaldo (que solo existe mientras la hoja no diga nada)."""
    try:
        path = os.environ.get("PERIOD_DATA_PATH") or "/opt/dashboard-inovitz/backend/data/period_data.json"
        from app.campanas import conekta
        data = conekta.cargar_json(path)
    except (FileNotFoundError, ValueError, OSError):
        return False
    for a in data.get("agentes_numeros") or []:
        if not _mismo_nombre(nombre, str(a.get("nombre") or "")):
            continue
        rol = " ".join(_tokens(a.get("rol")))
        if (inactivos and a.get("activo", True) is False) or (rol and not any(p in rol for p in PALABRAS_ROL)):
            return True
    return False


def respaldo(campana: str, inactivos: bool = True) -> List[str]:
    """La lista de respaldo (correo y nombre de quien Jeremy nombró), salvo que la hoja Agentes ya lo haya retirado."""
    base = list(SUPERVISORES_BASE.get(campana, []))
    if campana == os.environ.get("GUARDIA_CAMPANA", "conekta") and any(retirado_en_hoja(x, inactivos) for x in base if "@" not in x):
        return []
    return base


def _del_layout(campana: str) -> List[str]:
    """Supervisores y Team Leaders del layout de una campaña dada de alta desde el dashboard (ven y modifican lo mismo)."""
    try:
        from app.campanas import store as campanas_store
        out = []
        for p in campanas_store.lideres_de(campana):                              # por nombre y, si lo capturaron, por correo (el correo es lo que no se presta a confusión)
            if p.get("dn") or p.get("cn"):
                out.append(str(p.get("dn") or p.get("cn")))
            if p.get("mail"):
                out.append(str(p["mail"]))
        return out
    except Exception:                                      # noqa: BLE001
        return []


def _permisos_dados(campana: str) -> Dict[str, List[str]]:
    """Lo que Dirección dio o quitó desde Equipo (parche 18.12): {'dar': [nombres y correos], 'quitar': [nombres y correos]} de esa campaña."""
    out: Dict[str, List[str]] = {"dar": [], "quitar": []}
    try:
        from app.campanas import store as campanas_store
        for (slug, _emp), d in campanas_store.permisos_retros().items():
            if slug != campana:
                continue
            out["dar" if d.get("retros") else "quitar"].extend(x for x in (d.get("nombre"), d.get("mail")) if x)
    except Exception:                                      # noqa: BLE001
        pass
    return out


def _coincide(a: str, b: str) -> bool:
    if "@" in a or "@" in b:
        return a.strip().lower() == b.strip().lower()
    return _mismo_nombre(a, b)


def supervisores(campana: str) -> List[str]:
    """Nombres y correos de quien puede modificar esa campaña: los de siempre, más quien Dirección habilitó, menos a quien Dirección le quitó el permiso."""
    env = os.environ.get("ASISTENCIA_SUPERVISORES_" + campana.upper().replace("-", "_"), "")
    lista = ([x.strip() for x in env.split(",") if x.strip()]) + (_de_la_hoja() if campana == os.environ.get("GUARDIA_CAMPANA", "conekta") else []) + _del_layout(campana)
    g = _permisos_dados(campana)
    if g["quitar"]:
        lista = [x for x in lista if not any(_coincide(x, q) for q in g["quitar"])]
    lista += [x for x in g["dar"] if not any(_coincide(x, y) for y in lista)]
    return lista or (respaldo(campana) if not g["quitar"] else [])


def estado_persona(campana: str, nombre: str, mail: str = "") -> Dict[str, Any]:
    """Para la pantalla de Equipo: ¿esta persona puede hoy brindar retroalimentaciones en esa campaña? y ¿Dirección fijó algo explícito (True/False) o sigue lo de siempre (None)?"""
    puede = any(_coincide(x, y) for x in supervisores(campana) for y in (nombre, mail) if y)
    expl = None
    try:
        from app.campanas import store as campanas_store
        for (slug, _e), d in campanas_store.permisos_retros().items():
            if slug == campana and any(_coincide(x, y) for x in (d.get("nombre"), d.get("mail")) if x for y in (nombre, mail) if y):
                expl = bool(d.get("retros"))
    except Exception:                                      # noqa: BLE001
        pass
    return {"puede": puede, "explicito": expl}


def _nombres_sesion(session: Dict[str, Any]) -> List[str]:
    nombres = [str(session.get("nombre") or "")]
    try:
        from app.access.profiles import directory
        acc = directory._by_email.get(str(session.get("correo") or "").strip().lower())
        if acc is not None:
            nombres.append(acc.nombre)
    except Exception:                                      # noqa: BLE001
        pass
    return [n for n in nombres if n]


def lider_propio(session: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """La persona de «Liderazgo y administración» que es quien tiene la sesión (parche 19.0.3): por correo (el de su alta) o, si no lo tiene, por nombre completo.
    None si no se reconoce; entonces no puede pedir vacaciones desde ahí."""
    try:
        from app.campanas import store as campanas_store
        gente = campanas_store.lideres()
    except Exception:                                      # noqa: BLE001
        return None
    correo = str(session.get("correo") or "").strip().lower()
    if correo:
        for p in gente:
            if str(p.get("mail") or "").strip().lower() == correo:
                return p
    nombres = _nombres_sesion(session)
    hallados = [p for p in gente if any(_mismo_nombre(n, str(x or "")) for n in nombres for x in (p.get("dn"), p.get("cn")))]
    return hallados[0] if len(hallados) == 1 else None


def es_propio(session: Dict[str, Any], nombre: str) -> bool:
    """¿Ese nombre de la lista de Liderazgo es la persona de la sesión? Se compara el nombre exacto (sin acentos ni mayúsculas) contra su registro."""
    p = lider_propio(session)
    if not p:
        return False
    n = " ".join(_tokens(nombre))
    return bool(n) and n in {" ".join(_tokens(p.get(k))) for k in ("dn", "cn")}


def puede_modificar(campana: str, session: Dict[str, Any]) -> bool:
    perfil = session.get("perfil")
    if perfil == "Dirección":
        return True
    if campana == "lider":                                 # Liderazgo y administración: el supervisor la ve y solo pide sus propias vacaciones (ver routers/asistencia.py)
        return False
    if perfil != "Supervisor":
        return False
    if not activa():
        return True
    correo = str(session.get("correo") or "").strip().lower()
    nombres = _nombres_sesion(session)
    for s in supervisores(campana):
        if "@" in s:
            if correo and s.strip().lower() == correo:
                return True
        elif any(_mismo_nombre(n, s) for n in nombres):
            return True
    return False
