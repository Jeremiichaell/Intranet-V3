"""
Verificación aleatoria de presencia durante la guardia (2 retos por jornada).

Qué hace: mientras el agente tiene su jornada en curso, el sistema le pide DOS veces, en momentos aleatorios, volver a tomarse una foto y
compartir su ubicación. Si la ubicación queda a más de GUARDIA_RETO_METROS (500 por omisión) de la de su entrada, o si no responde en
GUARDIA_RETO_VENTANA_MIN (15 por omisión) minutos, se avisa por correo a los destinatarios de ASISTENCIA_NOTIFY_TO (Ramsés y Jeremy por omisión).

Sin tablas nuevas: los momentos de los retos no se guardan, se CALCULAN con una función pseudoaleatoria (HMAC con SESSION_SECRET) de
No. de Empleado + fecha + número de reto, así que el agente no puede adivinarlos y el servidor siempre obtiene los mismos. Lo que sí se guarda
va en guardia_evidencia con tipo 'reto1' / 'reto2' (foto y ubicación) o, si no respondió, una fila 'reto1'/'reto2' sin foto ni ubicación
(foto_ok = ubic_ok = 0) que queda como "sin respuesta" y evita avisar dos veces.
Cada reto cae dentro de su franja (minutos después de la entrada): reto 1 entre 60 y 240, reto 2 entre 270 y 450.
Aplica a las guardias de sábado y domingo y a la jornada Home office de entre semana (Auxiliares); la cuenta de demostración entre semana solo si GUARDIA_RETOS_DEMO=1. Se apaga con GUARDIA_RETOS=off.
Privacidad: el correo lleva persona, hora y distancia aproximada; NO lleva foto ni coordenadas (esas viven en la base, solo para TI).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import logging
import math
import os
import threading
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from app.guardias import store
from app.guardias.store import Evidencia, Registro, local, sesion

log = logging.getLogger("guardia.retos")

N_RETOS = 2
BANDAS = {1: (60, 240), 2: (270, 450)}            # minutos después de la entrada
ASINCRONO = True                                   # los correos salen en un hilo aparte; las pruebas lo ponen en False
_LOCK = threading.Lock()


def _env_on(nombre: str) -> bool:
    return os.environ.get(nombre, "").strip().lower() in ("1", "true", "si", "sí", "yes")


def activo() -> bool:
    return os.environ.get("GUARDIA_RETOS", "").strip().lower() != "off"


def ventana() -> dt.timedelta:
    try:
        m = float(os.environ.get("GUARDIA_RETO_VENTANA_MIN", "15"))
    except ValueError:
        m = 15.0
    return dt.timedelta(minutes=max(1.0, m))


def metros_max() -> float:
    try:
        return max(50.0, float(os.environ.get("GUARDIA_RETO_METROS", "500")))
    except ValueError:
        return 500.0


def aplica(num: str, fecha_iso: str) -> bool:
    """Retos en las guardias de fin de semana y en la jornada Home office de entre semana (esa solo existe como registro si Auxiliares la creó con foto y
    ubicación). La cuenta de demostración entre semana solo si se enciende GUARDIA_RETOS_DEMO."""
    if not activo():
        return False
    try:
        d = dt.date.fromisoformat(fecha_iso)
    except ValueError:
        return False
    if d.weekday() >= 5:
        return True
    return not store.es_demo(num) or _env_on("GUARDIA_RETOS_DEMO")


def _secreto() -> bytes:
    return (os.environ.get("SESSION_SECRET") or "guardia-retos").encode("utf-8")


def momento(num: str, fecha: str, k: int, entrada: dt.datetime) -> dt.datetime:
    """Hora (UTC sin zona) en que le toca el reto k a esa persona ese día."""
    lo, hi = BANDAS[k]
    d = hmac.new(_secreto(), f"{num}|{fecha}|{k}".encode("utf-8"), hashlib.sha256).digest()
    frac = int.from_bytes(d[:4], "big") / 2 ** 32
    return entrada + dt.timedelta(minutes=lo + int(frac * (hi - lo)))


def distancia_m(la1: float, lo1: float, la2: float, lo2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(la1), math.radians(la2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lo2 - lo1) / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _lejos(ent: Optional[Evidencia], ev: Evidencia) -> Optional[float]:
    """Distancia en metros si la ubicación del reto se considera DIFERENTE de la de la entrada; None si es la misma zona (o no se puede comparar)."""
    if ent is None or ent.lat is None or ent.lon is None or ev.lat is None or ev.lon is None:
        return None
    d = distancia_m(ent.lat, ent.lon, ev.lat, ev.lon)
    # se descuenta el margen de error que reportó el propio equipo (la ubicación por Wi-Fi puede errar cientos de metros)
    margen = (ent.precision_m or 0) + (ev.precision_m or 0)
    return d if (d > metros_max() and d > margen) else None


def _evs(s, reg_id: int) -> Dict[str, Evidencia]:
    out: Dict[str, Evidencia] = {}
    for e in s.execute(select(Evidencia).where(Evidencia.registro_id == reg_id).order_by(Evidencia.id)).scalars().all():
        out.setdefault(e.tipo, e)
    return out


def _vivo(r: Registro, now: dt.datetime) -> bool:
    """Conectada: latido reciente, o con avisos activos (push) y la jornada del día abierta: puede tener la pestaña cerrada y se le avisa al dispositivo."""
    if r.salida is not None:
        return False
    if (now - r.ping).total_seconds() <= store.PING_VIVO_SEG:
        return True
    return r.fecha == store.hoy_local(now).isoformat() and store.alcanzable(r.num)


def estados(s, r: Registro, now: dt.datetime) -> List[Dict[str, Any]]:
    """Estado de cada reto de ese registro: prog (aún no toca) | pend (hay que responder ya) | ok | lejos | sr (sin respuesta) | na (no aplicó)."""
    if not aplica(r.num, r.fecha):
        return []
    evs = _evs(s, r.id)
    ent = evs.get("entrada")
    out: List[Dict[str, Any]] = []
    try:
        from app.guardias import pausas                     # comida y tiempo personal: un reto que cae en una pausa se pospone
        pz = pausas.para_retos(s, r, now) if pausas.activo() else []
    except Exception:                                       # noqa: BLE001
        pz = []
    for k in range(1, N_RETOS + 1):
        due0 = momento(r.num, r.fecha, k, r.entrada)
        due = pausas.diferir(due0, pz) if pz else due0
        ev = evs.get(f"reto{k}")
        d: Dict[str, Any] = {"k": k, "due": due if due is not None else due0, "dif": bool(pz) and (due is None or due != due0) and ev is None}
        if ev is not None:
            if not (ev.foto_ok and ev.ubic_ok):
                d["estado"] = "sr"
            else:
                dist = _lejos(ent, ev)
                d["estado"], d["dist"] = ("lejos", dist) if dist is not None else ("ok", None)
        elif due is None or now < due:                          # aún no toca (o cayó en una pausa que sigue en curso)
            d["estado"] = "prog"
        elif now < due + ventana():
            d["estado"] = "pend" if _vivo(r, now) else ("na" if r.salida is not None and r.salida <= due else "prog")
        elif (r.salida is None or r.salida > due) and (r.ping >= due or f"push{k}" in evs):       # estuvo conectado después de la hora del reto (o se le avisó a su dispositivo) y no respondió a tiempo
            d["estado"] = "sr_pendiente"                                    # aún sin marcar en la base; lo marca barrer()
        else:
            d["estado"] = "na"
        out.append(d)
    return out


def resumen(s, r: Registro, now: dt.datetime) -> Optional[Dict[str, int]]:
    """Para el dash: cuántos retos van bien, cuántos con ubicación diferente, cuántos sin respuesta y cuántos faltan."""
    es = estados(s, r, now)
    if not es:
        return None
    c = lambda *x: sum(1 for e in es if e["estado"] in x)          # noqa: E731
    return {"n": N_RETOS, "ok": c("ok"), "lejos": c("lejos"), "sr": c("sr", "sr_pendiente"), "pend": c("pend", "prog")}


def pendiente_de(num: str, now: Optional[dt.datetime] = None) -> Optional[Dict[str, Any]]:
    """El reto que el agente debe responder AHORA (None si no hay): {k, vence (HH:MM CDMX), seg (segundos que le quedan)}."""
    now = now or store.ahora()
    barrer(now)
    with sesion() as s:
        regs = s.execute(select(Registro).where(Registro.num == num, Registro.salida.is_(None),
                                                Registro.fecha.in_(_fechas(now)))).scalars().all()
        for r in regs:
            for e in estados(s, r, now):
                if e["estado"] == "pend":
                    fin = e["due"] + ventana()
                    return {"k": e["k"], "vence": local(fin).strftime("%H:%M"), "seg": max(0, int((fin - now).total_seconds()))}
    return None


def _fechas(now: dt.datetime) -> List[str]:
    hoy = store.hoy_local(now)
    return [hoy.isoformat(), (hoy - dt.timedelta(days=1)).isoformat()]


def responder(num: str, foto: bytes, mime: str, lat: float, lon: float, prec: Optional[float], ua: str, now: Optional[dt.datetime] = None) -> None:
    """Guarda la foto y la ubicación del reto pendiente; si la ubicación es diferente, avisa por correo."""
    now = now or store.ahora()
    aviso = None
    with sesion() as s:
        regs = s.execute(select(Registro).where(Registro.num == num, Registro.salida.is_(None), Registro.fecha.in_(_fechas(now)))).scalars().all()
        for r in regs:
            pend = next((e for e in estados(s, r, now) if e["estado"] == "pend"), None)
            if pend is None:
                continue
            ev = store._evidencia(f"reto{pend['k']}", r.id, foto, mime, lat, lon, prec, None, ua, now)
            s.add(ev)
            r.ping = now                                      # responder es una señal de presencia: la salida estimada no queda antes de esto
            s.flush()
            dist = _lejos(_evs(s, r.id).get("entrada"), ev)
            s.commit()
            if dist is not None:
                aviso = ("lejos", r.nombre, num, r.fecha, pend["k"], now, dist)
            break
        else:
            raise store.Conflicto("No tienes una verificación pendiente.")
    if aviso:
        _avisa(*aviso)


def barrer(now: Optional[dt.datetime] = None) -> int:
    """Marca como 'sin respuesta' (y avisa por correo) los retos vencidos de las guardias de hoy y de ayer. Devuelve cuántos marcó."""
    now = now or store.ahora()
    if not activo():
        return 0
    avisos = []
    with _LOCK:
        with sesion() as s:
            regs = s.execute(select(Registro).where(Registro.fecha.in_(_fechas(now)))).scalars().all()
            for r in regs:
                for e in estados(s, r, now):
                    if e["estado"] == "sr_pendiente":
                        s.add(store._evidencia(f"reto{e['k']}", r.id, None, None, None, None, None, None, "", now))
                        pe = _evs(s, r.id).get(f"push{e['k']}")
                        avisos.append(("sr", r.nombre, r.num, r.fecha, e["k"], e["due"] + ventana(), None, pe.capturado if pe is not None else None))
            if avisos:
                s.commit()
    for a in avisos:
        _avisa(*a)
    return len(avisos)


# ---------------------------------------------------------------- correo
def _texto(tipo: str, nombre: str, num: str, fecha: str, k: int, cuando: dt.datetime, dist: Optional[float], push_hora: Optional[dt.datetime] = None) -> Dict[str, str]:
    hora = local(cuando).strftime("%H:%M")
    if tipo == "lejos":
        asunto = f"Guardia: {nombre} ({num}) respondió la verificación desde otra ubicación"
        cuerpo = (f"{nombre} (No. de Empleado {num}) respondió la verificación {k} de {N_RETOS} de su guardia del {fecha} a las {hora} (hora CDMX) "
                  f"desde un lugar a unos {int(round(dist / 10.0) * 10)} m de donde registró su entrada (el aviso se manda a partir de {int(metros_max())} m).")
    else:
        asunto = f"Guardia: {nombre} ({num}) no respondió la verificación"
        cuerpo = (f"{nombre} (No. de Empleado {num}) no respondió la verificación {k} de {N_RETOS} de su guardia del {fecha} "
                  f"en los {int(ventana().total_seconds() // 60)} minutos que tenía (venció a las {hora}, hora CDMX), estando conectado.")
        if push_hora is not None:
            cuerpo = (f"{nombre} (No. de Empleado {num}) no respondió la verificación {k} de {N_RETOS} de su guardia del {fecha} en los "
                      f"{int(ventana().total_seconds() // 60)} minutos que tenía (venció a las {hora}, hora CDMX). Tenía la guardia abierta y avisos activos: se le envió la "
                      f"notificación a su dispositivo a las {local(push_hora).strftime('%H:%M')}. Puede que no la haya visto (ahorro de batería, modo No molestar, "
                      f"equipo apagado): confírmalo con la persona antes de concluir algo.")
    pie = ("\n\nMensaje automático del Dashboard Inovitz. No incluye foto ni coordenadas: esa evidencia está en la base de guardias (acceso restringido a TI). "
           "La supervisión debe revisarlo con la persona antes de concluir algo: la ubicación del celular o la computadora puede ser imprecisa.")
    return {"subject": asunto, "text": cuerpo + pie}


def _avisa(tipo: str, nombre: str, num: str, fecha: str, k: int, cuando: dt.datetime, dist: Optional[float], push_hora: Optional[dt.datetime] = None) -> None:
    def _envia() -> None:
        try:
            from app.notify import mailer
            m = _texto(tipo, nombre, num, fecha, k, cuando, dist, push_hora)
            ok, detalle = mailer.send(mailer.notify_recipients(), m["subject"], m["text"])
            log.info("guardia %s reto %s (%s): correo %s (%s)", num, k, tipo, "enviado" if ok else "NO enviado", detalle)
        except Exception:                                  # noqa: BLE001  (un correo que falla no debe tumbar el registro)
            log.exception("guardia %s reto %s: no se pudo avisar", num, k)
    if ASINCRONO:
        threading.Thread(target=_envia, daemon=True).start()
    else:
        _envia()
