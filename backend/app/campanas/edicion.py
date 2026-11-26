"""
Edición de una persona ya dada de alta (parche 18.11): nombre, No. de empleado, correo, ingreso, posición y horario.

Se guarda como un lote 'personal' nuevo con la misma clave (el más reciente gana), así que queda en el Historial de cargas y se puede deshacer.
Si cambia el No. de empleado, la fila del número anterior queda marcada con `movida_a` y deja de existir.

El horario lleva historia (`hh`): cada cambio rige «a partir de» una fecha y lo anterior conserva su horario, para que un cambio de 10 a 7 no vuelva
retardos o faltas los días de antes. `ent/sal/ci/cf` siempre son el horario vigente más reciente (lo que leen Auxiliares, checador y demás).
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional, Tuple

from app.bitacora import validar as V
from app.campanas import store, validar

CAMPOS = ("pat", "mat", "nom", "puesto", "pos", "mail", "ing", "ent", "sal", "ci", "cf")
HORARIO = ("ent", "sal", "ci", "cf")


def fila_de(p: Dict[str, Any]) -> Dict[str, Any]:
    """La fila (como la lee el validador) de una persona ya guardada."""
    pos = list(p.get("pos") or [])
    fila = {"emp": str(p.get("emp") or ""), "pat": p.get("pat") or "", "mat": p.get("mat") or "", "nom": p.get("nom") or "",
            "rol": store.ROL_TEXTO.get(p.get("rol"), p.get("rol")), "ing": p.get("ing") or "", "mail": p.get("mail") or "",
            "ent": p.get("ent") or "", "sal": p.get("sal") or "", "ci": p.get("ci") or "", "cf": p.get("cf") or ""}
    if p.get("rol") == "administrativo":
        fila["pos"] = p.get("puesto") or ""
    else:
        for k, v in zip(("pos", "pos2", "pos3"), pos):
            fila[k] = v
    return fila


def horario_de(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: (d.get(k) or None) for k in HORARIO}


def historia(p: Dict[str, Any], nuevo: Dict[str, Any], desde: str) -> Optional[List[Dict[str, Any]]]:
    """La historia de horarios con el cambio nuevo, o None si el horario no cambió. El primer renglón (desde «») es el horario con el que la persona entró."""
    if horario_de(p) == horario_de(nuevo):
        return None
    hh = [dict(x) for x in (p.get("hh") or [])]
    if not hh:
        hh = [dict(horario_de(p), desde="")]
    hh = [x for x in hh if x.get("desde") != desde]
    hh.append(dict(horario_de(nuevo), desde=desde))
    hh.sort(key=lambda x: x.get("desde") or "")
    return hh


def fecha_desde(texto: str, hoy: dt.date) -> Tuple[Optional[str], Optional[str]]:
    """(AAAA-MM-DD, error) de «vigente desde»: vacío = hoy; no puede pasar de 60 días adelante ni ser anterior a 2020."""
    t = V.tc(texto)
    if not t:
        return hoy.isoformat(), None
    f = V._fecha_alta(t)
    if f is None or f is False:
        return None, "«Vigente desde»: usa AAAA-MM-DD o DD/MM/AAAA"
    if f < dt.date(2020, 1, 1) or f > hoy + dt.timedelta(days=60):
        return None, "«Vigente desde» fuera de rango"
    return f.isoformat(), None


def preparar(p: Dict[str, Any], cambios: Dict[str, Any], nuevo_emp: str, desde: str, ctx: validar.Contexto, hoy: dt.date, campana_nueva: str = "") -> Dict[str, Any]:
    """Valida la edición. Devuelve {'er': [...], 'av': [...], 'datos': persona nueva | None, 'filas': [filas por guardar], 'cambio': [lo que cambió]}."""
    fila = fila_de(p)
    for k in CAMPOS:
        if cambios.get(k) is None:
            continue
        v = cambios[k]
        if k == "pos":
            lista = [x for x in (v if isinstance(v, list) else str(v).split(";")) if str(x).strip()]
            for kk in ("pos", "pos2", "pos3"):
                fila.pop(kk, None)
            for kk, x in zip(("pos", "pos2", "pos3"), lista):
                fila[kk] = str(x).strip()
        elif k == "puesto":
            if p.get("rol") == "administrativo":
                fila["pos"] = str(v)
        else:
            fila[k] = v
    if nuevo_emp:
        fila["emp"] = nuevo_emp.strip()
    if nuevo_emp and nuevo_emp.strip() in ctx.propios:
        return {"er": ["No. de empleado ya es de " + str(ctx.propios[nuevo_emp.strip()].get("dn") or nuevo_emp)], "av": [], "datos": None, "filas": [], "cambio": []}
    res = validar.validar_personal([fila], ctx)[0]
    out = {"er": res["er"], "av": res["av"], "datos": None, "filas": [], "cambio": []}
    if res["er"] or res["datos"] is None:
        return out
    datos = dict({k: v for k, v in p.items() if k not in ("lote", "baja", "conexion")}, **res["datos"])
    f_desde, e = fecha_desde(desde, hoy)
    if e:
        out["er"] = [e]
        return out
    hh = historia(p, datos, f_desde)
    if hh is not None:
        datos["hh"] = hh
    elif p.get("hh"):
        datos["hh"] = p["hh"]
    for k in ("nom", "pat", "mat", "dn", "emp", "mail", "ing") + (("puesto",) if p.get("rol") == "administrativo" else ()):
        if (p.get(k) or None) != (datos.get(k) or None):
            out["cambio"].append(k)
    if (p.get("pos") or []) != (datos.get("pos") or []):
        out["cambio"].append("pos")
    if hh is not None:
        out["cambio"].append("horario")
    if campana_nueva:
        out["cambio"].append("campana")
    if not out["cambio"]:
        out["er"] = ["No cambiaste nada."]
        return out
    out["datos"] = datos
    nuevo = str(datos["emp"])
    out["filas"] = [{"clave": nuevo, "datos": datos}]
    if nuevo != str(p["emp"]):
        out["filas"].append({"clave": str(p["emp"]), "datos": {"emp": str(p["emp"]), "movida_a": nuevo}})
    return out


ETIQUETA = {"nom": "nombre", "pat": "apellido", "mat": "apellido", "dn": "nombre", "emp": "No. de empleado", "mail": "correo", "ing": "ingreso", "puesto": "puesto", "pos": "posición", "horario": "horario", "campana": "campaña"}


def detalle(p: Dict[str, Any], cambio: List[str], extra: str = "") -> str:
    vistos: List[str] = []
    for c in cambio:
        e = ETIQUETA.get(c, c)
        if e not in vistos:
            vistos.append(e)
    return f"Edición de {p.get('dn') or p.get('cn') or p.get('emp')} ({', '.join(vistos)})" + (f" {extra}" if extra else "")


def horario_en(p: Dict[str, Any], dia: str) -> Dict[str, Any]:
    """El horario que regía ese día (AAAA-MM-DD) según la historia; sin historia, el único que hay."""
    hh = p.get("hh") or []
    if not hh:
        return horario_de(p)
    vigente = hh[0]
    for x in hh:
        if (x.get("desde") or "") <= dia:
            vigente = x
    return horario_de(vigente)
