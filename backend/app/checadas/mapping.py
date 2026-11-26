"""
Traduce lo que devuelve la API de asistencia al formato interno (compacto) y filtra por campaña.

*** Los nombres de campo salen de la referencia de TI (20-oct-2026), cuyo texto llegó cortado en varios puntos.
Todo lo que depende de esos nombres está en ESTE archivo (y se lee con .get, sin romperse si falta algo):
cuando llegue el openapi.json basta con ajustar aquí. ***
Privacidad: el token del dashboard ve solo la empresa INOVITZ (confirmado por TI, 21-oct-2026) y NO se puede limitar por área o campaña;
aquí se descarta todo lo que no sea de la campaña (por No. de Empleado de la hoja Agentes).
"""
from __future__ import annotations

import json
import os
import re
from datetime import date as dt_date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple


def clean_num(v: Any) -> str:
    s = str(v).strip() if v is not None else ""
    return re.sub(r"\.0+$", "", s)


def to_min(v: Any) -> Optional[int]:
    """'09:12:00' | '09:12' | '2026-09-29T08:57:27' -> minutos desde medianoche (sin zona horaria: hora de CDMX)."""
    if v is None or v == "":
        return None
    m = re.search(r"(\d{1,2}):(\d{2})", str(v))
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    return h * 60 + mi if 0 <= h <= 24 and 0 <= mi <= 59 else None


def _int(v: Any) -> int:
    try:
        return max(0, int(round(float(v))))
    except (TypeError, ValueError):
        return 0


def norm_dia(d: Dict[str, Any]) -> Optional[Tuple[str, str, str, Dict[str, Any]]]:
    """-> (num, fecha, nombre, registro compacto) o None si el renglón no sirve."""
    num = clean_num(d.get("num"))
    fecha = str(d.get("fecha") or "")[:10]
    if not num or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha):
        return None
    inc = [str(x) for x in (d.get("incidencias") or []) if x]
    rec = {
        "e": to_min(d.get("entrada")), "s": to_min(d.get("salida")),
        "j": _int(d.get("minutos_jornada", d.get("minututos_jornada"))),       # (el texto recibido traía un typo)
        "r": _int(d.get("minutos_retardo")), "sa": _int(d.get("minutos_salida_anticipada")),
        "x": _int(d.get("minutos_extra")), "i": inc,
    }
    return num, fecha, str(d.get("nombre") or "").strip(), rec


def norm_semanal(w: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    num = clean_num(w.get("num"))
    if not num or not w.get("semana"):
        return None
    return {"num": num, "semana": str(w["semana"]), "inicio": str(w.get("inicio") or "")[:10], "dias": _int(w.get("dias")),
            "x": _int(w.get("minutos_extra")), "dob": _int(w.get("minutos_dobles")), "tri": _int(w.get("minutos_triples"))}


def merge_asistencia(cache: Dict[str, Any], payload: Dict[str, Any], nums: Set[str]) -> int:
    """Suma al caché los días/semanas de `payload` que pertenecen a `nums`. Devuelve cuántos días se tocaron."""
    days, names, n = cache.setdefault("days", {}), cache.setdefault("names", {}), 0
    for raw in payload.get("dias") or []:
        r = norm_dia(raw)
        if not r or r[0] not in nums:
            continue
        num, fecha, nombre, rec = r
        days.setdefault(num, {})[fecha] = rec
        if nombre:
            names[num] = nombre
        n += 1
    ws = {(w["num"], w["semana"]): w for w in cache.get("semanales", [])}
    for raw in payload.get("horas_extra_semanales") or []:
        w = norm_semanal(raw)
        if w and w["num"] in nums:
            ws[(w["num"], w["semana"])] = w
    cache["semanales"] = sorted(ws.values(), key=lambda w: (w["semana"], w["num"]))
    return n


def trim(cache: Dict[str, Any], keep_from: str) -> None:
    """Descarta lo anterior a keep_from (AAAA-MM-DD) para que el caché no crezca sin límite."""
    for num in list(cache.get("days", {})):
        cache["days"][num] = {f: v for f, v in cache["days"][num].items() if f >= keep_from}
        if not cache["days"][num]:
            del cache["days"][num]
    wk = (dt_date.fromisoformat(keep_from) - timedelta(days=7)).isoformat()
    cache["semanales"] = [w for w in cache.get("semanales", []) if (w.get("inicio") or "9999") >= wk]


def conekta_nums() -> Dict[str, str]:
    """{num: nombre} de la hoja Agentes de la bitácora (campo 'agentes_numeros' de period_data.json).
    Vacío si la bitácora aún no trae el No. de Empleado o si el cron todavía no regenera el archivo."""
    path = os.environ.get("PERIOD_DATA_PATH") or "/opt/dashboard-inovitz/backend/data/period_data.json"
    try:
        from app.campanas import conekta                    # period_data.json con las ediciones y bajas hechas desde Equipo encima
        data = conekta.cargar_json(path)
    except (FileNotFoundError, ValueError, OSError):
        return {}
    out = {}
    for a in data.get("agentes_numeros") or []:
        n = clean_num(a.get("num"))
        if n:
            out[n] = str(a.get("nombre") or "").strip()
    try:                                                    # lectura en vivo de la bitácora (altas y correcciones de nombre/número que el proceso programado aún no trae): gana sobre period_data mientras sea más nueva
        from app.guardias import agentes
        for n, a in agentes.vigentes().items():
            out[clean_num(n)] = a["nombre"]
    except Exception:                                       # noqa: BLE001
        pass
    try:                                                    # solo el equipo operativo: el líder de proyecto y el supervisor (agentes.NO_ELEGIBLES) no entran a Checadas, a la sincronización ni a las horas extra
        from app.guardias import agentes
        out = {n: nombre for n, nombre in out.items() if agentes.es_elegible(nombre)}
    except Exception:                                       # noqa: BLE001
        pass
    return out


def _agentes_de_campanas_nuevas() -> Dict[str, Dict[str, str]]:
    """{slug: {num: nombre}} de los agentes de las campañas dadas de alta desde el dashboard («Nueva campaña»), sin las bajas."""
    try:
        from app.campanas import store as cstore
        return {slug: {clean_num(p["emp"]): str(p.get("cn") or p.get("dn") or "").strip() for p in cstore.agentes_de(slug) if p.get("emp")}
                for slug in cstore.definidas()}
    except Exception:                                       # noqa: BLE001
        return {}


def nums_de(camp: str) -> Dict[str, str]:
    """{num: nombre} de quien pertenece a la campaña. Una campaña dada de alta desde el dashboard se limita a los agentes de su layout
    (el biométrico trae a toda la empresa); las demás (Conekta) siguen con la hoja Agentes, sin la gente de las campañas nuevas."""
    if camp == "lider":                                     # «Liderazgo y administración»: los Team Leaders y Supervisores de las campañas dadas de alta desde el dashboard
        try:
            from app.campanas import store as cstore
            return {clean_num(p["emp"]): str(p.get("cn") or p.get("dn") or "").strip() for p in cstore.lideres() if p.get("emp")}
        except Exception:                                   # noqa: BLE001
            return {}
    nuevas = _agentes_de_campanas_nuevas()
    if camp in nuevas:
        return dict(nuevas[camp])
    if camp not in {c.strip() for c in os.environ.get("ASISTENCIA_CAMPANAS", "conekta").split(",") if c.strip()}:
        return {}                                           # una campaña desconocida o ya deshecha nunca hereda la lista de Conekta
    ajenos = {n for gente in nuevas.values() for n in gente}
    try:                                                    # quien ya está en «Liderazgo y administración» (el supervisor de Conekta, por ejemplo) checa allá, no como agente
        from app.campanas import store as cstore
        ajenos |= {clean_num(p["emp"]) for p in cstore.lideres() if p.get("emp")}
    except Exception:                                       # noqa: BLE001
        pass
    return {n: nombre for n, nombre in conekta_nums().items() if n not in ajenos}


# ---------------------------------------------------------------- horas extra
# Desde el 1-oct-2026 RH tiene APAGADO el cálculo de horas extra en el sistema de asistencia (las autoriza el jefe directo y
# van por nómina): minutos_extra llega siempre en 0. Mientras siga así, el dashboard calcula la extra con la regla de la
# campaña (salida − entrada − 1 h de comida fija − 8 h de labor) para que el supervisor la autorice. Si RH vuelve a encender su
# cálculo (aparece alguna extra de RH en un día desde la fecha de corte), manda RH otra vez, sin tocar nada.
# Tolerancia (decisión de Jeremy, 24-oct-2026): solo cuenta como extra lo que pasa de 15 min (ASISTENCIA_EXTRA_TOL_MIN, 15 por omisión).
RH_EXTRA_OFF_DESDE = os.environ.get("ASISTENCIA_RH_EXTRA_OFF_DESDE") or "2026-10-01"
JORNADA_LABOR = 480      # 8 h de labor
COMIDA = 60              # 1 h de comida que se descuenta siempre (no todos checan comida)


def _tol() -> int:
    try:
        return max(0, int(os.environ.get("ASISTENCIA_EXTRA_TOL_MIN", "15")))
    except ValueError:
        return 15


def rh_extra_activo(cache: Dict[str, Any]) -> bool:
    """True si RH volvió a calcular extras: hay extra de RH en algún día desde la fecha de corte."""
    for dias in cache.get("days", {}).values():
        for fecha, d in dias.items():
            if d.get("g"):
                continue                                         # guardia de fin de semana (registrada en el dash): no es un cálculo de RH
            if fecha >= RH_EXTRA_OFF_DESDE and (d.get("x", 0) > 0 or "Hora extra" in (d.get("i") or [])):
                return True
    for w in cache.get("semanales", []):
        if (w.get("inicio") or "") >= RH_EXTRA_OFF_DESDE and w.get("x", 0) > 0:
            return True
    return False


def extra_propia(d: Dict[str, Any]) -> int:
    """Minutos de extra con la regla de la campaña; 0 si falta entrada/salida o la salida no es posterior (turno que cruza medianoche)."""
    e, s = d.get("e"), d.get("s")
    if e is None or s is None or s <= e:
        return 0
    ex = (s - e) - COMIDA - JORNADA_LABOR
    return ex if ex > _tol() else 0


def guardia_como_jornada(camp: str) -> bool:
    """Regla de la guardia de fin de semana por campaña. 'jornada' (Conekta): la guardia es parte de su jornada, sale de su bolsa de horas; no es
    hora extra, no se autoriza ni aparece en el panel de extras. 'extra': pasa por autorización del supervisor como hora extra. Se puede
    cambiar o agregar campañas con GUARDIA_REGLAS="conekta:jornada,otra:extra"; una campaña sin regla se trata como 'extra'."""
    import os
    reglas = {"conekta": "jornada"}
    for par in (os.environ.get("GUARDIA_REGLAS") or "").split(","):
        if ":" in par:
            k, v = par.split(":", 1)
            reglas[k.strip().lower()] = v.strip().lower()
    return reglas.get((camp or "").lower(), "extra") == "jornada"


def extra_efectiva(fecha: str, d: Dict[str, Any], rh_on: bool) -> Tuple[int, str]:
    """-> (minutos, fuente) con fuente 'rh' (cálculo oficial), 'dash' (calculada aquí) o 'guardia' (fin de semana: cuentan todas las horas
    registradas, salida − entrada − 1 h de comida, sin umbral de 8 h ni tolerancia; siempre pasan por autorización del supervisor)."""
    if d.get("g"):
        return d.get("x", 0), "guardia"
    if rh_on or fecha < RH_EXTRA_OFF_DESDE:
        return d.get("x", 0), "rh"
    return extra_propia(d), "dash"


def semanales_efectivos(cache: Dict[str, Any], days_eff: Dict[str, Dict[str, int]]) -> List[Dict[str, Any]]:
    """Semanas ISO de RH tal cual para lo anterior a la semana de la fecha de corte; para esa semana y las siguientes se rehacen con las
    extras efectivas por día (las primeras 9 h de la semana dobles y el resto triples, como lo describió TI)."""
    corte = dt_date.fromisoformat(RH_EXTRA_OFF_DESDE)
    lunes_corte = (corte - timedelta(days=corte.weekday())).isoformat()
    out = [w for w in cache.get("semanales", []) if (w.get("inicio") or "9999") < lunes_corte]
    acc: Dict[Tuple[str, str], List[int]] = {}
    for num, dias in days_eff.items():
        for fecha, x in dias.items():
            if x <= 0:
                continue
            f = dt_date.fromisoformat(fecha)
            lunes = (f - timedelta(days=f.weekday())).isoformat()
            if lunes < lunes_corte:
                continue
            a = acc.setdefault((num, lunes), [0, 0])
            a[0] += x
            a[1] += 1
    for (num, lunes), (tot, n) in sorted(acc.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        iso = dt_date.fromisoformat(lunes).isocalendar()
        out.append({"num": num, "semana": f"{iso[0]}-S{iso[1]:02d}", "inicio": lunes, "dias": n, "x": tot,
                    "dob": min(tot, 540), "tri": max(tot - 540, 0), "src": "dash"})
    return out


# ---------------------------------------------------------------- identificador opaco hacia el navegador
def public_id(camp: str, num: str) -> str:
    """El No. de Empleado (PIN del biométrico) no viaja al navegador: se le manda un identificador estable derivado con HMAC
    (clave: ASISTENCIA_ID_SALT, o el token del servidor, o un valor fijo si no hay ninguno). El servidor traduce de vuelta."""
    import hashlib
    import hmac
    key = (os.environ.get("ASISTENCIA_ID_SALT") or os.environ.get("ASISTENCIA_API_TOKEN") or "inovtiz").encode()
    return "e" + hmac.new(key, f"{camp}|{num}".encode(), hashlib.sha256).hexdigest()[:12]
