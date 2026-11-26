"""
Tiempo de comida y tiempo personal durante la guardia de fin de semana.

Qué hace: el agente avisa desde su pantalla cuándo sale a comer (una vez por jornada) o a un momento personal (las veces que haga falta, sin dar
motivo) y cuándo regresa. El sistema guarda solo la hora de inicio y de fin (tabla guardia_pausa; sin foto ni ubicación) y:
  - mientras haya una pausa en curso NO se le pide la verificación aleatoria; si un reto cae dentro de la pausa, se pospone y se le pide
    GUARDIA_RETO_REPROGRAMA_MIN (10 por omisión) minutos después de que regrese (ver retos.py);
  - el dash muestra cuánto duró su comida y su tiempo personal y marca los excesos (solo se ven, no se bloquea nada):
      comida de más de GUARDIA_COMIDA_MAX_MIN (60), personal de más de GUARDIA_PERSONAL_MAX_MIN (15) seguidos o GUARDIA_PERSONAL_TOTAL_MIN (45) en el día;
  - NO cambia las horas: la comida sigue descontándose como 1 hora fija (store.COMIDA). El tiempo real es informativo.
Reglas: una pausa a la vez; la comida una sola vez; no se puede iniciar una pausa con una verificación pendiente; si el agente termina su jornada
con una pausa abierta, se cierra con la hora de la salida y queda "sin cierre". Se apaga con GUARDIA_PAUSAS=off.
Solo aplica a los registros de guardia (sábado y domingo y la cuenta de demostración): son los únicos que existen en guardia_registro.
"""
from __future__ import annotations

import datetime as dt
import os
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select

from app.guardias import store
from app.guardias.store import Conflicto, Pausa, Registro, sesion

TIPOS = ("comida", "personal")
NOMBRE = {"comida": "comida", "personal": "tiempo personal"}


def _num_env(nombre: str, defecto: float) -> float:
    try:
        return max(1.0, float(os.environ.get(nombre, defecto)))
    except ValueError:
        return float(defecto)


def activo() -> bool:
    return os.environ.get("GUARDIA_PAUSAS", "").strip().lower() != "off"


def comida_max() -> int:
    return int(_num_env("GUARDIA_COMIDA_MAX_MIN", 60))


def personal_max() -> int:
    return int(_num_env("GUARDIA_PERSONAL_MAX_MIN", 15))


def personal_total_max() -> int:
    return int(_num_env("GUARDIA_PERSONAL_TOTAL_MIN", 45))


def reprograma() -> dt.timedelta:
    return dt.timedelta(minutes=_num_env("GUARDIA_RETO_REPROGRAMA_MIN", 10))


# ---------------------------------------------------------------- lectura
def _abierto(s, num: str, now: dt.datetime) -> Optional[Registro]:
    """La guardia sin cerrar de hoy o, si cruzó la medianoche, de ayer."""
    hoy = store.hoy_local(now)
    regs = s.execute(select(Registro).where(Registro.num == num, Registro.salida.is_(None),
                                            Registro.fecha.in_([hoy.isoformat(), (hoy - dt.timedelta(days=1)).isoformat()]))
                     .order_by(Registro.fecha.desc())).scalars().all()
    return regs[0] if regs else None


def _filas(s, reg_id: int) -> List[Pausa]:
    return s.execute(select(Pausa).where(Pausa.registro_id == reg_id).order_by(Pausa.inicio, Pausa.id)).scalars().all()


def intervalos(s, r: Registro, now: dt.datetime) -> List[Dict[str, Any]]:
    """Pausas de ese registro ya interpretadas: {tipo, ini, fin (None = en curso), sc (sin cierre)}.
    Una pausa sin fin cuya jornada ya no está viva (cerrada o sin latidos) se da por terminada en la salida o en el último latido y queda 'sin cierre'."""
    out: List[Dict[str, Any]] = []
    for p in _filas(s, r.id):
        if p.fin is not None:
            out.append({"tipo": p.tipo, "ini": p.inicio, "fin": p.fin, "sc": bool(p.auto)})
        elif r.salida is None and (now - r.ping).total_seconds() <= store.REANUDA_SEG:        # en curso (se tolera la pestaña cerrada hasta REANUDA_SEG)
            out.append({"tipo": p.tipo, "ini": p.inicio, "fin": None, "sc": False})
        else:
            out.append({"tipo": p.tipo, "ini": p.inicio, "fin": max(p.inicio, r.salida or r.ping), "sc": True})
    return out


def _seg(x: Dict[str, Any], now: dt.datetime) -> float:
    return max(0.0, ((x["fin"] or now) - x["ini"]).total_seconds())


def resumen(s, r: Registro, now: dt.datetime) -> Optional[Dict[str, Any]]:
    """Para el dash: {c: idle|run|done, cm: minutos de comida, pn: veces personal, pm: minutos personal, en: pausa en curso, sc: hay alguna sin cierre, al: excesos}."""
    if not activo():
        return None
    iv = intervalos(s, r, now)
    com = [x for x in iv if x["tipo"] == "comida"]
    per = [x for x in iv if x["tipo"] == "personal"]
    cs = sum(_seg(x, now) for x in com)
    ps = sum(_seg(x, now) for x in per)
    en = next((x["tipo"] for x in iv if x["fin"] is None), None)
    al = []
    if cs > comida_max() * 60:
        al.append("comida")
    if any(_seg(x, now) > personal_max() * 60 for x in per):
        al.append("personal")
    elif ps > personal_total_max() * 60:
        al.append("personal_total")
    return {"c": "idle" if not com else ("run" if com[0]["fin"] is None else "done"), "cm": int(round(cs / 60.0)),
            "pn": len(per), "pm": int(round(ps / 60.0)), "en": en, "sc": any(x["sc"] for x in iv), "al": al}


def para_retos(s, r: Registro, now: dt.datetime) -> List[Tuple[dt.datetime, Optional[dt.datetime]]]:
    return [(x["ini"], x["fin"]) for x in intervalos(s, r, now)]


def diferir(due: dt.datetime, pz: List[Tuple[dt.datetime, Optional[dt.datetime]]]) -> Optional[dt.datetime]:
    """Hora real del reto: si cae dentro de una pausa se pasa a (fin de la pausa + reprograma). None si cae en una pausa que sigue en curso."""
    d = due
    movido = True
    while movido:
        movido = False
        for ini, fin in pz:
            if ini <= d and (fin is None or d < fin):
                if fin is None:
                    return None
                d = fin + reprograma()
                movido = True
    return d


def estado_agente(num: str, now: Optional[dt.datetime] = None) -> Optional[Dict[str, Any]]:
    """Lo que necesita la pantalla del agente: estado de comida y personal, segundos transcurridos y si tiene una verificación pospuesta."""
    now = now or store.ahora()
    if not activo():
        return None
    with sesion() as s:
        r = _abierto(s, num, now)
        if r is None:
            return None
        iv = intervalos(s, r, now)
        com = [x for x in iv if x["tipo"] == "comida"]
        per = [x for x in iv if x["tipo"] == "personal"]
        pend = None
        try:
            from app.guardias import retos
            pend = any(e.get("dif") for e in retos.estados(s, r, now))
        except Exception:                                   # noqa: BLE001
            pend = False
        pz = [(x["ini"], x["fin"]) for x in iv]
        return {"comida": {"estado": "idle" if not com else ("run" if com[0]["fin"] is None else "done"),
                           "seg": int(sum(_seg(x, now) for x in com))},
                "personal": {"en": any(x["fin"] is None for x in per), "seg": int(sum(_seg(x, now) for x in per if x["fin"] is None)),
                             "n": sum(1 for x in per if x["fin"] is not None), "min": int(round(sum(_seg(x, now) for x in per if x["fin"] is not None) / 60.0))},
                "dif": bool(pend), "pz": bool(pz), "lim": {"c": comida_max(), "p": personal_max(), "t": personal_total_max()}}


# ---------------------------------------------------------------- escritura
def iniciar(num: str, tipo: str, now: Optional[dt.datetime] = None) -> None:
    now = now or store.ahora()
    if tipo not in TIPOS:
        raise Conflicto("Tipo de pausa no válido.")
    if not activo():
        raise Conflicto("El registro de comida y tiempo personal no está activo.")
    with sesion() as s:
        r = _abierto(s, num, now)
        if r is None:
            raise Conflicto("Primero registra tu entrada.")
        if (now - r.ping).total_seconds() > store.REANUDA_SEG:
            raise Conflicto("Tu guardia se cerró por inactividad. Avisa a tu supervisor para que la revise.")
        ps = _filas(s, r.id)
        if any(p.fin is None for p in ps):
            raise Conflicto("Ya tienes una comida o un tiempo personal en curso: termínalo primero.")
        if tipo == "comida" and any(p.tipo == "comida" for p in ps):
            raise Conflicto("Tu comida de hoy ya quedó registrada.")
        from app.guardias import retos
        if any(e["estado"] == "pend" for e in retos.estados(s, r, now)):
            raise Conflicto("Tienes una verificación pendiente: respóndela (foto y ubicación) antes de salir.")
        s.add(Pausa(registro_id=r.id, tipo=tipo, inicio=now))
        r.ping = now
        s.commit()


def terminar(num: str, tipo: str, now: Optional[dt.datetime] = None) -> None:
    now = now or store.ahora()
    if tipo not in TIPOS:
        raise Conflicto("Tipo de pausa no válido.")
    with sesion() as s:
        r = _abierto(s, num, now)
        if r is None:
            raise Conflicto("No tienes una guardia abierta.")
        p = next((x for x in _filas(s, r.id) if x.tipo == tipo and x.fin is None), None)
        if p is None:
            raise Conflicto(f"No tienes {NOMBRE[tipo]} en curso.")
        p.fin = max(now, p.inicio)
        if (now - r.ping).total_seconds() <= store.REANUDA_SEG:
            r.ping = now
        s.commit()


def reanuda(num: str, now: Optional[dt.datetime] = None) -> None:
    """Al volver a abrir la pantalla con una pausa en curso (cerró la pestaña a comer), la jornada se retoma si el hueco es menor a REANUDA_SEG."""
    now = now or store.ahora()
    if not activo():
        return
    with sesion() as s:
        r = _abierto(s, num, now)
        if r is None or (now - r.ping).total_seconds() > store.REANUDA_SEG:
            return
        if s.execute(select(Pausa.id).where(Pausa.registro_id == r.id, Pausa.fin.is_(None))).first() is not None:
            r.ping = now
            s.commit()
