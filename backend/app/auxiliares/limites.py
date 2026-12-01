"""
Límites de Auxiliares (parche 18.25): Comida 60 min (una vez al día) y Personal/baño 15 min (cada vez).

  · El agente ve en su pantalla un aviso suave cuando le quedan pocos minutos (10 de comida, 3 de personal) y otro cuando ya pasó; si tiene los avisos del
    dispositivo activos, además recibe una sola notificación por tramo cuando está por terminar su tiempo.
  · El supervisor de la campaña (y Dirección) ve en la campana del dash a quién ya rebasó su tiempo (mientras sigue pasado y una hora después de que regresó).

Todo se calcula con los mismos tramos de `aux_evento` (nada nuevo en la base). Los tramos seguidos del mismo estado se juntan: un corte de conexión a media comida
no «reinicia» el reloj, y la comida suma todo lo del día porque solo se usa una vez. Los límites son de consulta: no bloquean ni sancionan a nadie.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from app.auxiliares import store


def _n(nombre: str, defecto: int) -> int:
    try:
        v = int(os.environ.get(nombre, "") or defecto)
    except ValueError:
        return defecto
    return v if v > 0 else defecto


LIMITE = {"com": _n("AUXILIARES_LIM_COMIDA", 60), "des": _n("AUXILIARES_LIM_DESAYUNO", 15), "per": _n("AUXILIARES_LIM_PERSONAL", 15)}
AVISO = {"com": _n("AUXILIARES_AVISO_COMIDA", 10), "des": _n("AUXILIARES_AVISO_DESAYUNO", 3), "per": _n("AUXILIARES_AVISO_PERSONAL", 3)}      # minutos que quedan cuando se le avisa al agente
TEXTO = {"com": "Comida", "des": "Desayuno", "per": "Personal"}
RECIENTE_MIN = 60                                                                                  # cuánto sigue viéndose en la campana un exceso ya terminado


def para_pantalla() -> Dict[str, Dict[str, int]]:
    return {k: {"lim": LIMITE[k], "aviso": AVISO[k]} for k in LIMITE}


def _dur(g: Dict[str, Any], ahora_min: float) -> float:
    return max(0.0, (ahora_min if g["b"] is None else g["b"]) - g["a"])


def corridas(segs: List[Dict[str, Any]], ahora_min: float) -> List[Dict[str, Any]]:
    """Corridas con límite de un día: {estado, a, fin, usado, limite, sobre, abierta}. `segs` = tramos {s, a, b} en minutos locales (b = None si sigue abierto)."""
    segs = sorted(segs, key=lambda g: g["a"])
    out: List[Dict[str, Any]] = []
    unicas: Dict[str, Dict[str, Any]] = {}                                                       # Comida y Desayuno se usan una sola vez al día: se suma todo lo del día
    cur: Optional[Dict[str, Any]] = None
    for i, g in enumerate(segs):
        s = g["s"]
        if s not in LIMITE:
            cur = None
            continue
        d = _dur(g, ahora_min)
        if s in ("com", "des"):
            u = unicas.get(s)
            if u is None:
                u = unicas[s] = {"estado": s, "a": g["a"], "fin": g["b"], "usado": 0.0}
                out.append(u)
            u["usado"] += d
            u["fin"] = g["b"]
            continue
        if cur is not None and cur["estado"] == s and i > 0 and segs[i - 1] is cur["_ult"]:
            cur["usado"] += d
            cur["fin"] = g["b"]
            cur["_ult"] = g
        else:
            cur = {"estado": s, "a": g["a"], "fin": g["b"], "usado": d, "_ult": g}
            out.append(cur)
    for c in out:
        c.pop("_ult", None)
        c["limite"] = LIMITE[c["estado"]]
        c["abierta"] = c["fin"] is None
        c["sobre"] = max(0.0, c["usado"] - c["limite"])
    return out


def abierta(segs: List[Dict[str, Any]], ahora_min: float) -> Optional[Dict[str, Any]]:
    """La corrida con límite que sigue en curso (el agente está en Comida o Personal ahora), o None."""
    for c in corridas(segs, ahora_min):
        if c["abierta"]:
            return c
    return None


def _hhmm(m: Optional[float]) -> Optional[str]:
    return None if m is None else f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def excesos_hoy(now: Optional[dt.datetime] = None) -> Dict[str, List[Dict[str, Any]]]:
    """{campaña: [exceso, …]} de hoy: los que siguen pasados (`abierta`) y los que terminaron hace menos de una hora. Más pasado primero."""
    now = now or store.ahora()
    h = store.hoy(now)
    ahora_min = store.minutos(now)
    with contextlib.closing(store.sesion()) as s:
        evs = list(s.execute(select(store.Evento).where(store.Evento.fecha == h).order_by(store.Evento.ini, store.Evento.id)).scalars())
    por: Dict[tuple, List[Any]] = {}
    for e in evs:
        por.setdefault((e.campana, e.num), []).append(e)
    out: Dict[str, List[Dict[str, Any]]] = {}
    for (camp, num), lst in por.items():
        segs = store._segs(lst, now, vivo=True)
        for c in corridas(segs, ahora_min):
            if c["usado"] <= c["limite"]:
                continue
            if not c["abierta"] and c["fin"] is not None and ahora_min - c["fin"] > RECIENTE_MIN:
                continue
            last = sorted(lst, key=lambda x: (x.ini, x.id))[-1]
            out.setdefault(camp, []).append({
                "num": num, "nombre": last.nombre, "estado": c["estado"], "texto": TEXTO[c["estado"]], "mod": last.modo,
                "usado": round(c["usado"], 1), "limite": c["limite"], "sobre": round(c["sobre"], 1), "abierta": c["abierta"],
                "desde": _hhmm(c["a"]), "hasta": _hhmm(c["fin"]), "clave": f"{h}|{num}|{c['estado']}|{int(c['a'])}"})
    for v in out.values():
        v.sort(key=lambda x: (not x["abierta"], -x["sobre"]))
    return out


def excesos_ayer(now: Optional[dt.datetime] = None) -> Dict[str, List[Dict[str, Any]]]:
    """{campaña: [exceso, …]} de AYER (ya cerrados): el supervisor que entra al día siguiente ve quién se pasó de su Comida o de su Personal. Más pasado primero."""
    now = now or store.ahora()
    ayer = (store.local(now).date() - dt.timedelta(days=1)).isoformat()
    with contextlib.closing(store.sesion()) as s:
        evs = list(s.execute(select(store.Evento).where(store.Evento.fecha == ayer).order_by(store.Evento.ini, store.Evento.id)).scalars())
    por: Dict[tuple, List[Any]] = {}
    for e in evs:
        por.setdefault((e.campana, e.num), []).append(e)
    out: Dict[str, List[Dict[str, Any]]] = {}
    for (camp, num), lst in por.items():
        segs = store._segs(lst, now, vivo=False)
        last = sorted(lst, key=lambda x: (x.ini, x.id))[-1]
        for c in corridas(segs, 24 * 60.0):
            if c["usado"] <= c["limite"]:
                continue
            out.setdefault(camp, []).append({
                "num": num, "nombre": last.nombre, "estado": c["estado"], "texto": TEXTO[c["estado"]], "mod": last.modo, "dia": "ayer", "fecha": ayer,
                "usado": round(c["usado"], 1), "limite": c["limite"], "sobre": round(c["sobre"], 1), "abierta": False,
                "desde": _hhmm(c["a"]), "hasta": _hhmm(c["fin"]), "clave": f"{ayer}|{num}|{c['estado']}|{int(c['a'])}"})
    for v in out.values():
        v.sort(key=lambda x: -x["sobre"])
    return out


def por_terminar(now: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
    """Agentes con Comida o Personal abierto al que le quedan ≤ AVISO minutos (y todavía no se pasa): para el aviso al dispositivo del agente."""
    now = now or store.ahora()
    h = store.hoy(now)
    ahora_min = store.minutos(now)
    with contextlib.closing(store.sesion()) as s:
        abiertos = list(s.execute(select(store.Evento).where(store.Evento.fecha == h, store.Evento.fin.is_(None))).scalars())
        nums = {e.num for e in abiertos if e.estado in LIMITE}
        evs = list(s.execute(select(store.Evento).where(store.Evento.fecha == h, store.Evento.num.in_(nums)).order_by(store.Evento.ini, store.Evento.id)).scalars()) if nums else []
    por: Dict[str, List[Any]] = {}
    for e in evs:
        por.setdefault(e.num, []).append(e)
    out = []
    for num, lst in por.items():
        c = abierta(store._segs(lst, now, vivo=True), ahora_min)
        if not c:
            continue
        resta = c["limite"] - c["usado"]
        if 0 < resta <= AVISO[c["estado"]]:
            out.append({"num": num, "estado": c["estado"], "resta": resta, "clave": f"{h}|{num}|{c['estado']}|{int(c['a'])}"})
    return out
