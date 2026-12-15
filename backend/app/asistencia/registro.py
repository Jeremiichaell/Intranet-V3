"""Récord de asistencia de UN agente para su pantalla (parche 18.24).

Es la misma regla que aplica el dashboard en el navegador (deriveData en dashboard.html), puesta en el servidor para que el agente vea lo mismo que
ven los supervisores:
  - Lo que el supervisor pone a mano manda: D descanso, V vacaciones, VU vacación urgente, FJ falta justificada, FI falta injustificada,
    INCG incapacidad; AM (asistencia a mano) se ve como asistencia y RM (retardo a mano) como retardo.
  - Lo demás sale de las checadas contra su horario: entrada hasta el minuto 10 después de la hora programada = asistencia (A); desde el minuto 11 = retardo (R).
    Día entre semana sin checada y sin nada capturado = falta (FI) cuando ya pasó el día, o cuando hoy van más de 60 minutos desde su hora de entrada.
    Una falta oficial de RH (incidencia «Falta» en el biométrico) también cuenta.
  - Guardias de fin de semana (G casa, GP presencial): entró = A o R contra la hora de la guardia; no entró = falta ya pasado el día.
Si una persona no tiene ninguna checada, no se adivina nada: solo salen las incidencias que capturó el supervisor.
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.asistencia import parser, store
from app.checadas import mapping
from app.checadas import store as cstore
from app.guardias import agentes

log = logging.getLogger("asistencia.registro")

RET_MIN = 10                                       # entrada hasta el minuto 10 = asistencia; desde el minuto 11, retardo (igual que RET_MIN del dashboard)
FALTA_MIN = 60                                     # hoy sin checada: falta pasados 60 minutos de su hora de entrada
PROT = {"D", "V", "VU", "FJ", "FI", "INCG", "BAJA"}        # decisiones del supervisor: mandan sobre lo que digan las checadas
TZ = ZoneInfo("America/Mexico_City")
DESDE = "2026-10-01"                               # el dash tiene datos de asistencia desde aquí
TEXTO = {"A": "Asistencia", "R": "Retardo", "FI": "Falta injustificada", "FJ": "Falta justificada", "D": "Descanso", "V": "Vacaciones", "VU": "Vacaciones",
         "INCG": "Incapacidad", "BAJA": "Baja del proyecto", "G": "Guardia home office", "GP": "Guardia presencial"}
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def _hm(m: Optional[int]) -> Optional[str]:
    return None if m is None else f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def _hist(h: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    ent = mapping.to_min(h.get("entrada", h.get("ent")))
    if ent is None:
        return None
    sal = mapping.to_min(h.get("salida", h.get("sal")))
    return {"desde": h.get("desde") or "", "ent": ent, "sal": sal if sal is not None else ent + 540}


def horario(camp: str, num: str) -> Optional[Dict[str, Any]]:
    """Horario del agente con su historia: {ent, sal, hist:[{desde, ent, sal}]} en minutos, o None si no tiene capturado."""
    num = agentes.limpia_num(num)
    fila: Optional[Dict[str, Any]] = None
    try:
        from app.auxiliares import roster
        for h in roster._datos().get("agentes_horarios") or []:
            if agentes.limpia_num(h.get("num")) == num:
                fila = h
                break
    except Exception:                                                         # noqa: BLE001
        log.exception("registro: no se pudo leer el horario de %s", num)
    if fila is None:                                                          # campaña nueva, o una alta de Conekta que la actualización cada hora todavía no pone en period_data.json
        try:
            from app.campanas import conekta, store as cs
            p = cs.persona(camp, num) if camp in cs.definidas() else conekta.persona(num)
            if p:
                fila = {"entrada": p.get("ent"), "salida": p.get("sal"), "hist": conekta.hist_navegador(p.get("hh"))}
        except Exception:                                                     # noqa: BLE001
            log.exception("registro: no se pudo leer el horario de %s en %s", num, camp)
            return None
    if not fila:
        return None
    base = _hist(fila)
    if base is None:
        return None
    base["hist"] = sorted([x for x in (_hist(h) for h in (fila.get("hist") or [])) if x], key=lambda x: x["desde"])
    return base


def _al_dia(h: Optional[Dict[str, Any]], d: str) -> Optional[Dict[str, Any]]:
    """El horario que regía ese día."""
    if not h or not h.get("hist"):
        return h
    v = h["hist"][0]
    for x in h["hist"]:
        if x["desde"] <= d:
            v = x
    return v


def _agente_ds(ds: Optional[Dict[str, Any]], num: str, nombre: str) -> Optional[Dict[str, Any]]:
    """Lo que el supervisor tiene capturado de esta persona en Asistencia, con la MISMA regla con la que el dash une los renglones (`parecido` en deriveData):
    mismo No. de empleado, mismas palabras en otro orden, o todas las palabras de uno están en el otro (mínimo dos) cuando el otro renglón no es de otro número.
    Si la persona está repartida en varios renglones (un nombre editado en Equipo, un apellido de menos), se juntan sus días y el último manda, como en la pantalla del
    supervisor. Antes solo se leía el primer renglón exacto: una asistencia puesta a mano en otro renglón no llegaba al agente y le salía falta o retardo."""
    if not ds:
        return None
    nt = set(agentes._tokens(nombre))
    clave = tuple(sorted(nt))
    hits: List[Dict[str, Any]] = []
    for a in ds.get("agents", []):
        an = mapping.clean_num(a.get("num"))
        at = set(agentes._tokens(a.get("name")))
        igual = bool(num) and an == num
        if not igual:
            if tuple(sorted(at)) == clave or parser.norm_name(a.get("name")) == parser.norm_name(nombre):
                igual = True
            elif not (an and num and an != num):                                   # otro número = otra persona
                corto, largo = (at, nt) if len(at) <= len(nt) else (nt, at)
                igual = len(corto) >= 2 and corto <= largo
        if igual:
            hits.append(a)
    if not hits:
        return None
    if len(hits) == 1:
        return hits[0]
    junto: Dict[str, Any] = dict(hits[0])
    junto["days"], junto["gh"] = {}, {}
    for a in hits:
        junto["days"].update(a.get("days") or {})
        junto["gh"].update(a.get("gh") or {})
    return junto


def _primera_checada(cache: Dict[str, Any], num: str, fecha: str) -> Optional[int]:
    """Primera checada de ese día que todavía no está en el cálculo oficial (cache["days"]): las de hoy (cache["hoy"]) y las crudas de un día de fin de semana
    (cache["finde"]). Es la misma fuente con la que Auxiliares deja entrar al agente (auxiliares.store.checada): si ahí tiene checada, aquí también."""
    ps = ((cache.get("finde") or {}).get(fecha) or {}).get("p") or {}
    if ps.get(num):
        return ps[num][0]
    h = cache.get("hoy") or {}
    if h.get("fecha") == fecha and (h.get("p") or {}).get(num):
        return h["p"][num][0]
    return None


def _cache_con_guardias(camp: str) -> Dict[str, Any]:
    from app.routers import checadas as rc                                    # import tardío: ese módulo importa a medio dash
    nums = mapping.nums_de(camp)
    return rc._con_guardias(camp, cstore.load_cache(camp), nums)


def _hhmm_min(h: str) -> int:
    return int(h[:2]) * 60 + int(h[3:5])


def tarde(e: int, sc: Optional[Dict[str, Any]]) -> bool:
    """True si la entrada `e` (minutos) llega al minuto 11 o más del horario `sc`. Si el turno cruza la medianoche, llegar pasada la medianoche es tarde (no 12 h antes)."""
    if not sc:
        return False
    d = e - sc["ent"]
    if sc.get("cruza") and d < -720:
        d += 1440
    return d > RET_MIN


def codigos(camp: str, num: str, nombre: str, desde: str, hasta: str, hoy: Optional[dt.date] = None, ahora_min: Optional[int] = None,
            cache: Optional[Dict[str, Any]] = None, ds: Optional[Dict[str, Any]] = None, hor: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """{fecha: {c: código, e: entrada, s: salida, g: guardia}} entre `desde` y `hasta` (incluidos) con la regla del dashboard. Solo días con código."""
    num = mapping.clean_num(num)
    now = dt.datetime.now(TZ)
    hoy = hoy or now.date()
    ahora_min = now.hour * 60 + now.minute if ahora_min is None else ahora_min
    hoy_s = hoy.isoformat()
    if cache is None:
        cache = _cache_con_guardias(camp)
    if ds is None:
        ds = store.load(camp)
    if hor is None:
        hor = horario(camp, num)
    a = _agente_ds(ds, num, nombre)
    cap: Dict[str, str] = {}
    man: Dict[str, str] = {}
    gh: Dict[str, Any] = dict((a or {}).get("gh") or {})
    for d, c in ((a or {}).get("days") or {}).items():
        if c == "AM":
            cap[d], man[d] = "A", "A"
        elif c == "RM":
            cap[d], man[d] = "R", "R"
        else:
            cap[d] = "FI" if c == "F" else c
    rec = (cache.get("days") or {}).get(num) or {}
    out: Dict[str, Dict[str, Any]] = {}
    ini = dt.date.fromisoformat(desde)
    fin = dt.date.fromisoformat(hasta)
    # el cálculo de A/R/F arranca el primer día con cualquier registro de la persona (aunque sea una falta de RH) y llega hasta hoy
    con_registro = sorted(d for d, x in rec.items() if x.get("e") is not None or "Falta" in (x.get("i") or []))
    for f_ in [k for k in ((cache.get("finde") or {})) if ((cache.get("finde") or {}).get(k) or {}).get("p", {}).get(num)] + [(cache.get("hoy") or {}).get("fecha") or ""]:
        if f_ and _primera_checada(cache, num, f_) is not None and f_ not in con_registro:
            con_registro.append(f_)                                           # quien solo tiene la checada de hoy también ya tiene registro (Jorge Francisco, 9:07)
    con_registro.sort()
    primero = con_registro[0] if con_registro else None
    d = ini
    while d <= fin:
        ds_ = d.isoformat()
        cur = cap.get(ds_)
        code = cur
        x = rec.get(ds_)
        if x is None or x.get("e") is None:
            e0 = _primera_checada(cache, num, ds_)                            # checada de hoy (o de un fin de semana) que el cálculo oficial aún no trae
            if e0 is not None:
                x = dict(x or {}, e=e0)
        if primero and ds_ >= primero and ds_ <= hoy_s and not (cur in PROT or cur in ("G", "GP") or ds_ in man):
            sc = _al_dia(hor, ds_)
            ex = ((cache.get("ext") or {}).get(num) or {}).get(ds_)
            if ex:                                                           # jornada extemporánea programada: ese día el horario es el suyo (presencial o home), no el de su plantilla
                sc = {"ent": _hhmm_min(ex["ini"]), "cruza": _hhmm_min(ex["fin"]) < _hhmm_min(ex["ini"])}
            calc = None
            if x and x.get("e") is not None:
                calc = "A" if (x.get("g") and not (x.get("gd") and not x.get("gop"))) or x.get("gop") else ("R" if tarde(x["e"], sc) else "A")        # parche 19.1.4: el home office de un agente (gd) se mide contra su horario, como el presencial; la guardia de fin de semana y el modo operativo de supervisores no tienen retardo
            elif x and "Falta" in (x.get("i") or []):
                calc = "FI"
            elif sc and d.weekday() < 5 and (ds_ < hoy_s or ahora_min >= sc["ent"] + FALTA_MIN):
                calc = "FI"
            if calc:
                code = calc
        if cur in ("G", "GP") and ds_ <= hoy_s and primero:               # guardia marcada por el supervisor: entró = A/R contra la hora de la guardia; no entró = falta ya pasado el día
            g = gh.get(ds_)
            sc = _al_dia(hor, ds_)
            start = g[0] if g else (sc["ent"] if sc else None)
            reg = bool(x and x.get("g") and x.get("e") is not None)
            if reg:
                code = "R" if (start is not None and x["e"] - start > RET_MIN) else "A"
            elif ds_ < hoy_s or (start is not None and ahora_min >= start + FALTA_MIN):
                code = "FI"
            else:
                code = cur
        if code:
            out[ds_] = {"c": code, "e": x.get("e") if x else None, "s": x.get("s") if x else None}
            g_ = gh.get(ds_)
            if cap.get(ds_) in ("G", "GP") and g_ and g_[0] is not None and g_[1] is not None:
                out[ds_]["h"] = f"{_hm(g_[0])} a {_hm(g_[1])}"                        # parche 19.1.3: el horario que le programó el supervisor a su guardia
        d += dt.timedelta(days=1)
    return out


def mes(camp: str, num: str, nombre: str, mes_s: str, hoy: Optional[dt.date] = None, **kw: Any) -> Dict[str, Any]:
    """El mes completo del agente para su pantalla: totales y los días con su código (los días futuros solo si traen vacaciones/descanso programados)."""
    hoy = hoy or dt.datetime.now(TZ).date()
    try:
        y, m = int(mes_s[:4]), int(mes_s[5:7])
        primero = dt.date(y, m, 1)
    except (ValueError, TypeError):
        raise ValueError("Mes inválido (usa AAAA-MM).")
    if not (dt.date(2026, 10, 1) <= primero <= dt.date(hoy.year, hoy.month, 1) + dt.timedelta(days=62)):
        raise ValueError("Ese mes no está disponible.")
    ultimo = (dt.date(y + (m == 12), (m % 12) + 1, 1)) - dt.timedelta(days=1)
    cods = codigos(camp, num, nombre, primero.isoformat(), ultimo.isoformat(), hoy=hoy, **kw)
    tot = {k: 0 for k in ("A", "R", "FI", "FJ", "V", "D", "INCG", "G")}
    dias: List[Dict[str, Any]] = []
    d = primero
    while d <= ultimo:
        s = d.isoformat()
        x = cods.get(s)
        c = x["c"] if x else None
        k = "V" if c == "VU" else ("G" if c == "GP" else c)
        if k in tot and (s <= hoy.isoformat() or k not in ("A", "R", "FI")):
            tot[k] += 1
        if c and (s <= hoy.isoformat() or c in ("V", "VU", "D", "INCG", "FJ", "G", "GP", "BAJA")):
            dias.append({"fecha": s, "dia": DIAS[d.weekday()], "codigo": "V" if c == "VU" else ("G" if c == "GP" else c), "texto": TEXTO.get(c, c),
                         "entrada": _hm(x.get("e")), "salida": _hm(x.get("s")), "futuro": s > hoy.isoformat(), "horario": x.get("h")})
        d += dt.timedelta(days=1)
    return {"mes": mes_s, "titulo": f"{MESES[m - 1].capitalize()} de {y}", "totales": tot, "dias": dias, "hoy": hoy.isoformat()}
