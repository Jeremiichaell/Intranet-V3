"""Tickets en vivo (parche 18.30, prototipo): varios tickets a la vez por agente, cada uno con su estado, y el panel del supervisor.

El agente (de las campañas con esta función, por omisión Conekta) registra cada ticket que toma: queda «trabajando» y puede llevar hasta `max` (6) a la vez. De cada uno decide
cómo va: seguir trabajándolo, dejarlo en espera (espera al cliente), escalarlo a otra área o cerrarlo, y puede retomar uno en espera. Mientras tenga al menos uno «trabajando»
su estado general es «Con ticket»; cuando no le queda ninguno regresa a «En línea». La carga abierta de una persona es lo que tiene «trabajando» (límite `max`); los tickets en
espera quedan listados aparte hasta que los cierre.

Cada ticket «trabajando» tiene su propio reloj (ventana de trabajo):
  · el semáforo mide el tiempo TOTAL trabajado en ese ticket (dejarlo en espera y retomarlo no reinicia el reloj): a los `ambar` min (20) se le pregunta al agente si
    necesita ayuda y a los `rojo` min (30) queda en rojo en el panel del supervisor (y le llega un aviso si se cumple la regla de avisos);
  · la presencia se revisa por ventana continua: a los `tope` min (35) seguidos se le pregunta «¿sigues con este ticket?»; si no responde en `gracia` min (2) ese ticket pasa a
    «sin cerrar» (`venc`) y deja de contar como trabajando;
  · «Ya respondí al cliente» marca el primer contacto y «Necesito ayuda» avisa al supervisor.
Los umbrales son parámetros (Dirección los cambia en el panel; se guardan en data/asistencia/auxiliares_tickets.json) y hay un modo observación: se mide todo y a nadie se le avisa.
Los tickets viven en la tabla `aux_ticket` (se crea sola con las demás de Auxiliares). Nada de esto sanciona: es para apoyar al agente y medir dónde se va el tiempo.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import or_, select

from app.asistencia import store as astore
from app.auxiliares import roster, store

Ticket = store.Ticket
Tipo = store.TicketTipo
Mov = store.TicketMov
DEFECTO: Dict[str, Any] = {"ambar": 20, "rojo": 30, "tope": 35, "gracia": 2, "pc_meta": 15, "max": 6, "observacion": False, "aviso": "combinado"}
AVISOS = ("combinado", "cada")                               # combinado: pidió ayuda, o 2 rojos del mismo agente en 2 h · cada: con cada rojo
ABIERTOS = ("trabajando", "espera", "venc")
RESULTADOS = ("cerrado", "escalado")
# Referencia histórica (bitácora de Conekta, tickets cerrados el mismo día, recepción → cierre): % de tickets que pasan de X minutos
HISTORICO = {"etiqueta": "Noviembre · tickets cerrados el mismo día (recepción → cierre)", "n": 184, "pasan": {"15": 68, "20": 55, "30": 34, "45": 24, "60": 17}}
CORTES = (15, 20, 30, 35, 45, 60)


def campanas() -> List[str]:
    return [c.strip() for c in (os.environ.get("AUXILIARES_TICKETS_CAMPANAS") or "conekta").split(",") if c.strip()]


def activo(camp: str) -> bool:
    return camp in campanas()


def _ruta() -> str:
    return os.path.join(astore.data_dir(), "auxiliares_tickets.json")


def params() -> Dict[str, Any]:
    p = dict(DEFECTO)
    try:
        with open(_ruta(), "r", encoding="utf-8") as f:
            d = json.load(f)
        for k in DEFECTO:
            if k in d:
                p[k] = d[k]
    except (FileNotFoundError, ValueError, OSError):
        pass
    return p


def guardar_params(nuevo: Dict[str, Any]) -> Dict[str, Any]:
    """Valida y guarda los parámetros. ValueError con un mensaje para la persona si algo no cuadra."""
    p = params()
    for k, tope in (("ambar", 240), ("rojo", 240), ("tope", 240), ("gracia", 240), ("pc_meta", 240), ("max", 20)):
        if k in nuevo and nuevo[k] is not None:
            try:
                v = int(nuevo[k])
            except (TypeError, ValueError):
                raise ValueError("Los tiempos y el máximo de tickets deben ser números.")
            if not (1 <= v <= tope):
                raise ValueError("El máximo de tickets va de 1 a 20." if k == "max" else "Los tiempos van de 1 a 240 minutos.")
            p[k] = v
    if "observacion" in nuevo:
        p["observacion"] = bool(nuevo["observacion"])
    if "aviso" in nuevo:
        if nuevo["aviso"] not in AVISOS:
            raise ValueError("La regla de avisos no existe.")
        p["aviso"] = nuevo["aviso"]
    if not (p["ambar"] < p["rojo"] <= p["tope"]):
        raise ValueError("Deben cumplirse: ámbar < rojo ≤ tope (por ejemplo 20, 30 y 35).")
    astore._atomic_write(_ruta(), json.dumps(p, ensure_ascii=False))
    return p


def validar_ticket(texto: Any) -> str:
    t = re.sub(r"^\s*#?\s*", "", str(texto or "")).strip()
    if not re.match(r"^\d{4,9}$", t):
        raise store.Conflicto("Pega el número del ticket (solo dígitos, por ejemplo 490412).")
    return t


def nivel(minutos: float, p: Dict[str, Any]) -> str:
    return "rojo" if minutos >= p["rojo"] else ("ambar" if minutos >= p["ambar"] else "verde")


def _ventana(t: Any, now: dt.datetime) -> float:
    """Minutos de la ventana de trabajo actual (0 si no está «trabajando»)."""
    return max(0.0, (now - t.t0).total_seconds() / 60.0) if (t.estado == "trabajando" and t.t0) else 0.0


def _trabajado(t: Any, now: dt.datetime) -> float:
    return (t.trab_s or 0.0) / 60.0 + _ventana(t, now)


# ---------------------------------------------------------------- vencimiento (lo llama store._repara)
def expirar(s: Any, num: Optional[str], now: dt.datetime) -> Tuple[int, Optional[dt.datetime]]:
    """Pasa a «venc» los tickets «trabajando» de esa persona cuya ventana ya pasó de tope + gracia. Devuelve (cuántos le quedan «trabajando», hora del último vencimiento)."""
    p = params()
    lim = dt.timedelta(minutes=p["tope"] + p["gracia"])
    cuando: Optional[dt.datetime] = None
    resta = 0
    cond = [Ticket.estado == "trabajando"] + ([Ticket.num == num] if num else [])
    for t in s.execute(select(Ticket).where(*cond)).scalars():
        if t.t0 is not None and now - t.t0 >= lim:
            t.trab_s = (t.trab_s or 0.0) + lim.total_seconds()
            t.estado, t.cambio = "venc", t.t0 + lim
            cuando = t.cambio if cuando is None or t.cambio > cuando else cuando
            t.t0 = None
        else:
            resta += 1
    s.flush()
    return resta, cuando


def _trabajando(s: Any, num: str) -> int:
    return len(list(s.execute(select(Ticket.id).where(Ticket.num == num, Ticket.estado == "trabajando")).scalars()))


# ---------------------------------------------------------------- acciones del agente
def _sincroniza_estado(num: str, now: dt.datetime) -> None:
    """«Con ticket» mientras tenga al menos uno trabajando; si no, «En línea»."""
    with contextlib.closing(store.sesion()) as s:
        n = _trabajando(s, num)
    est = store.dia_de(num, store.hoy(now), now)["estado"]
    if n > 0 and est == "on":
        store.cambiar(num, "tkt", None, now)
    elif n == 0 and est == "tkt":
        store.cambiar(num, "on", None, now)


# ---------------------------------------------------------------- tipo del ticket (subcategoría de la bitácora)
SEGMENTOS = ("SMB", "Enterprise")
ESTATUS_TXT = {"trabajando": "Trabajando", "espera": "En espera de respuesta", "escalado": "Escalado", "cerrado": "Resuelto", "venc": "Sin cerrar"}


def catalogo() -> List[Dict[str, Any]]:
    """Las subcategorías de cierre de la bitácora (pestaña Tipificaciones), en el orden de la hoja: [{catg, sub, sla, est}]. [] si no hay catálogo cargado."""
    try:
        from app.bitacora import fuente
        filas = fuente.catalogo_tipificaciones()
    except Exception:                                                         # noqa: BLE001  (sin catálogo el ticket se toma sin tipo; nunca tumba la pantalla)
        return []
    out: List[Dict[str, Any]] = []
    vistos = set()
    for v in filas:
        sub = v.get("Subcategoría (Tipificación de Cierre)") or v.get("Subcategoría")
        if not sub or str(sub).strip().lower() in vistos:
            continue
        vistos.add(str(sub).strip().lower())
        out.append({"catg": str(v.get("Categoría") or "").strip(), "sub": str(sub).strip(), "sla": str(v.get("SLA Esperado") or "").strip(), "est": str(v.get("Estatus Esperado") or "").strip()})
    return out


def CATALOGO_OBLIGA() -> bool:
    return bool(catalogo())


def _tipo_valido(sub: Any) -> Optional[Dict[str, Any]]:
    """La entrada del catálogo que corresponde a lo elegido (sin importar mayúsculas), o None si no mandaron nada. Algo que no está en el catálogo se rechaza."""
    t = str(sub or "").strip()
    if not t:
        return None
    for c in catalogo():
        if c["sub"].lower() == t.lower():
            return c
    raise store.Conflicto("Esa subcategoría no está en el catálogo de Tipificaciones. Elígela de la lista.")


def _seg_valido(seg: Any) -> Optional[str]:
    t = str(seg or "").strip()
    if not t:
        return None
    for x in SEGMENTOS:
        if x.lower() == t.lower():
            return x
    raise store.Conflicto("El segmento es SMB o Enterprise.")


ACCION_TXT = {"ayuda_baja": "Bajó la mano: ya no necesita ayuda", "tomo": "Tomó el ticket", "retomo": "Lo retomó", "tipo": "Registró los datos del ticket", "respondi": "Marcó el primer contacto con el cliente", "ayuda": "Pidió ayuda al supervisor",
              "sigo": "Siguió con el ticket", "espera": "Lo dejó en espera de respuesta del cliente", "escalado": "Lo escaló", "cerrado": "Lo resolvió", "comentario": "Dejó un comentario"}


def _mov(s: Any, t: Any, quien_num: str, quien_nombre: str, accion: str, detalle: Optional[str], now: dt.datetime) -> None:
    s.add(Mov(campana=t.campana, ticket=t.ticket, num=quien_num, nombre=quien_nombre, cuando=now, accion=accion, detalle=(detalle or None) and str(detalle)[:1200]))


def _hora_llego(texto: Any, now: dt.datetime) -> Optional[dt.datetime]:
    """«HH:MM» (hora local) → instante UTC de hoy; si esa hora todavía no llega, es de ayer (tickets de la noche anterior). None si no mandan nada."""
    t = str(texto or "").strip()
    if not t:
        return None
    m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", t)
    if not m:
        raise store.Conflicto("La hora en que llegó el ticket va como HH:MM (por ejemplo 10:42).")
    loc = store.local(now).replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    r = loc.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return r - dt.timedelta(days=1) if r > now + dt.timedelta(minutes=1) else r


def _completo(tp: Any) -> bool:
    """El ticket ya trae lo que se le pregunta al agente: segmento, subcategoría (si hay catálogo) y hora en que llegó."""
    return bool(tp and tp.segmento and tp.llego and (tp.sub or not CATALOGO_OBLIGA()))


def _pon_tipo(s: Any, t: Any, c: Optional[Dict[str, Any]], seg: Optional[str], now: dt.datetime, llego: Optional[dt.datetime] = None) -> None:
    """Guarda el tipo (subcategoría y categoría), el segmento y la hora de llegada del ticket; lo que no se manda se queda como estaba."""
    fila = s.get(Tipo, t.id)
    if fila is None:
        fila = Tipo(ticket_id=t.id, campana=t.campana, puesto=now)
        s.add(fila)
    if c is not None:
        fila.categoria, fila.sub = c["catg"], c["sub"]
    if seg:
        fila.segmento = seg
    if llego:
        fila.llego = llego
    fila.puesto = now


def _tipos_de(s: Any, ids: List[int]) -> Dict[int, Any]:
    if not ids:
        return {}
    return {x.ticket_id: x for x in s.execute(select(Tipo).where(Tipo.ticket_id.in_(ids))).scalars()}


def concentrado(camp: str, desde: str, hasta: str, now: Optional[dt.datetime] = None) -> List[List[Any]]:
    """Todos los tickets de la campaña entre dos fechas (día en que se tomaron), con su categoría y subcategoría: la primera fila son los encabezados."""
    now = now or store.ahora()
    cat = {c["sub"].lower(): c for c in catalogo()}
    with contextlib.closing(store.sesion()) as s:
        filas = list(s.execute(select(Ticket).where(Ticket.campana == camp, Ticket.fecha >= desde, Ticket.fecha <= hasta).order_by(Ticket.fecha, Ticket.tomado, Ticket.id)).scalars())
        tipos = _tipos_de(s, [t.id for t in filas])
    with contextlib.closing(store.sesion()) as s2:
        coment: Dict[str, List[str]] = {}
        for m in s2.execute(select(Mov).where(Mov.campana == camp, Mov.accion == "comentario", Mov.ticket.in_([t.ticket for t in filas] or [""])).order_by(Mov.cuando, Mov.id)).scalars():
            coment.setdefault(m.ticket, []).append(f"{m.nombre} ({store.local(m.cuando).strftime('%d/%m %H:%M')}): {m.detalle or ''}")
    out: List[List[Any]] = [["Fecha", "No. de Empleado", "Agente", "Ticket", "Segmento", "Categoría", "Subcategoría (Tipificación de Cierre)", "Estatus", "SLA Esperado", "Estatus Esperado",
                             "Hora que llegó el ticket", "Hora que lo tomó", "Minutos que tardó en tomarlo", "Hora de fin", "Minutos trabajados", "Minutos al primer contacto", "Pidió ayuda",
                             "Veces que renovó", "Comentarios"]]
    for t in filas:
        tp = tipos.get(t.id)
        c = cat.get(tp.sub.lower()) if (tp and tp.sub) else None
        espera = None if not (tp and tp.llego) else max(0.0, round((t.tomado - tp.llego).total_seconds() / 60.0, 1))
        out.append([t.fecha, t.num, t.nombre, t.ticket, (tp.segmento or "") if tp else "", (tp.categoria or "") if tp else "", (tp.sub or "") if tp else "", ESTATUS_TXT.get(t.estado, t.estado),
                    (c or {}).get("sla", ""), (c or {}).get("est", ""), store.local(tp.llego).strftime("%H:%M") if tp and tp.llego else "", store.local(t.tomado).strftime("%H:%M"),
                    "" if espera is None else espera, store.local(t.fin).strftime("%H:%M") if t.fin else "", round(_trabajado(t, now), 1),
                    "" if t.pc is None else round((t.pc - t.tomado).total_seconds() / 60.0, 1), "Sí" if t.ay else "No", int(t.ext or 0), " | ".join(coment.get(t.ticket, []))])
    return out


def tomar(num: str, ticket: Any, now: Optional[dt.datetime] = None, sub: Any = None, seg: Any = None) -> Dict[str, Any]:
    """Toma (o retoma) un ticket. Los datos que se le preguntan al agente (segmento, subcategoría, hora de llegada) se capturan en la tarjeta del ticket con la acción «tipo»;
    mientras falten, no puede dejarlo en espera, escalarlo ni cerrarlo."""
    now = now or store.ahora()
    tk = validar_ticket(ticket)
    elegido = _tipo_valido(sub)
    segmento = _seg_valido(seg)
    d = store.dia_de(num, store.hoy(now), now)
    if d["estado"] not in ("on", "tkt"):
        raise store.Conflicto("Para trabajar un ticket tienes que estar «En línea».")
    p = params()
    with contextlib.closing(store.sesion()) as s:
        store._repara(s, num, now)
        propio = s.execute(select(Ticket).where(Ticket.num == num, Ticket.ticket == tk, Ticket.estado.in_(ABIERTOS)).order_by(Ticket.id.desc())).scalars().first()
        if propio is not None and propio.estado == "trabajando":
            raise store.Conflicto(f"Ya estás trabajando el ticket #{tk}.")
        ajeno = s.execute(select(Ticket).where(Ticket.num != num, Ticket.ticket == tk, Ticket.estado.in_(ABIERTOS)).order_by(Ticket.id.desc())).scalars().first()
        if ajeno is not None:
            raise store.Conflicto(f"El ticket #{tk} ya lo tiene {ajeno.nombre}. Si es tuyo, pídele a tu supervisor que lo reasigne.")
        if _trabajando(s, num) >= p["max"]:
            raise store.Conflicto(f"Ya tienes {p['max']} tickets trabajando a la vez. Deja en espera, escala o cierra alguno antes de tomar otro.")
        if propio is not None:                                              # lo retoma (estaba en espera o se le pasó la ventana)
            propio.estado, propio.t0, propio.cambio = "trabajando", now, now
            t, ev_accion = propio, "retomo"
        else:
            ev = store._abierto(s, num)
            t = Ticket(campana=ev.campana if ev else store.campana_de(num), num=num, nombre=ev.nombre if ev else num, fecha=store.hoy(now), ticket=tk, estado="trabajando",
                       tomado=now, t0=now, trab_s=0.0, ext=0, cambio=now)
            s.add(t)
            s.flush()
            ev_accion = "tomo"
        if elegido or segmento:
            _pon_tipo(s, t, elegido, segmento, now)
        _mov(s, t, num, t.nombre, ev_accion, None, now)
        s.commit()
    _sincroniza_estado(num, now)
    return store.dia_de(num, store.hoy(now), now)


def accion(num: str, ticket: Any, que: str, now: Optional[dt.datetime] = None, sub: Any = None, seg: Any = None, llego: Any = None, texto: Any = None) -> Dict[str, Any]:
    now = now or store.ahora()
    if que not in ("respondi", "ayuda", "ayuda_baja", "sigo", "espera", "retomar", "cerrado", "escalado", "tipo", "comentario"):
        raise store.Conflicto("Esa acción no existe.")
    tk = validar_ticket(ticket)
    p = params()
    with contextlib.closing(store.sesion()) as s:
        store._repara(s, num, now)                                          # aplica primero lo que ya se venció
        t = s.execute(select(Ticket).where(Ticket.num == num, Ticket.ticket == tk, Ticket.estado.in_(ABIERTOS)).order_by(Ticket.id.desc())).scalars().first()
        if t is None:
            raise store.Conflicto(f"No tienes el ticket #{tk} abierto.")
        detalle: Optional[str] = None
        reg = que
        if que == "tipo":
            elegido, segmento, hora = _tipo_valido(sub), _seg_valido(seg), _hora_llego(llego, now)
            if not (elegido or segmento or hora):
                raise store.Conflicto("Contesta las preguntas del ticket: segmento (SMB o Enterprise), tipo (subcategoría) y hora en que llegó.")
            _pon_tipo(s, t, elegido, segmento, now, hora)
            tp = s.get(Tipo, t.id)
            detalle = " · ".join(x for x in [tp.segmento, tp.categoria, tp.sub, ("llegó a las " + store.local(tp.llego).strftime("%I:%M %p").lstrip("0")) if tp.llego else None] if x)
        elif que == "comentario":
            detalle = re.sub(r"\s+", " ", str(texto or "")).strip()
            if len(re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]", detalle)) < 3:
                raise store.Conflicto("Escribe un comentario con palabras: qué pasó y qué sigue.")
        elif que == "respondi":
            t.pc = t.pc or now
        elif que == "ayuda":
            t.ay = t.ay or now
        elif que == "ayuda_baja":
            t.ay = None
        elif que == "retomar":
            if t.estado == "trabajando":
                raise store.Conflicto(f"El ticket #{tk} ya está trabajándose.")
            if _trabajando(s, num) >= p["max"]:
                raise store.Conflicto(f"Ya tienes {p['max']} tickets trabajando a la vez.")
            t.estado, t.t0, t.cambio = "trabajando", now, now
            reg = "retomo"
        else:
            if que in ("espera", "escalado", "cerrado") and CATALOGO_OBLIGA() and not _completo(s.get(Tipo, t.id)):
                raise store.Conflicto("Antes de dejarlo en espera, escalarlo o cerrarlo, contesta las preguntas del ticket: segmento, tipo y hora en que llegó.")
            if t.estado == "trabajando" and t.t0 is not None:
                t.trab_s = (t.trab_s or 0.0) + (now - t.t0).total_seconds()
            if que == "sigo":
                if t.estado != "trabajando":
                    raise store.Conflicto(f"El ticket #{tk} ya no está trabajándose; retómalo.")
                t.ext, t.t0, t.cambio = int(t.ext or 0) + 1, now, now
            else:
                t.estado, t.t0, t.cambio = que, None, now
                if que in RESULTADOS:
                    t.fin = now
        _mov(s, t, num, t.nombre, reg, detalle, now)
        s.commit()
    _sincroniza_estado(num, now)
    return store.dia_de(num, store.hoy(now), now)


ESTADO_DE = {"tomo": "Trabajando", "retomo": "Trabajando", "espera": "En espera de respuesta", "escalado": "Escalado", "cerrado": "Resuelto"}


def historial(camp: str, ticket: Any, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Todos los movimientos de un ticket (de cualquier agente de la campaña), del más viejo al más nuevo, con cuánto duró cada estatus (como la mesa de control de IR)."""
    now = now or store.ahora()
    tk = validar_ticket(ticket)
    with contextlib.closing(store.sesion()) as s:
        movs = list(s.execute(select(Mov).where(Mov.campana == camp, Mov.ticket == tk).order_by(Mov.cuando, Mov.id)).scalars())
        filas = list(s.execute(select(Ticket).where(Ticket.campana == camp, Ticket.ticket == tk).order_by(Ticket.id.desc())).scalars())
        tp = _tipos_de(s, [filas[0].id]).get(filas[0].id) if filas else None
    abierto = bool(filas) and filas[0].estado in ABIERTOS
    est_idx = [i for i, m in enumerate(movs) if m.accion in ESTADO_DE]
    out: List[Dict[str, Any]] = []
    for i, m in enumerate(movs):
        dur, corre = None, False
        if m.accion in ESTADO_DE:
            sig = next((movs[j] for j in est_idx if j > i), None)
            if sig is not None:
                dur = (sig.cuando - m.cuando).total_seconds()
            elif abierto and m.accion != "cerrado" and m.accion != "escalado":
                dur, corre = (now - m.cuando).total_seconds(), True
        out.append({"cuando": store.local(m.cuando).strftime("%d/%m %H:%M"), "nombre": m.nombre, "que": ACCION_TXT.get(m.accion, m.accion), "estatus": ESTADO_DE.get(m.accion), "accion": m.accion,
                    "detalle": m.detalle or "", "dur_s": None if dur is None else max(0.0, round(dur)), "corre": corre, "cierra": m.accion in RESULTADOS})
    total = None
    if movs:
        total = ((now if abierto else movs[-1].cuando) - movs[0].cuando).total_seconds()
    return {"ticket": tk, "existe": bool(filas), "estado": filas[0].estado if filas else None, "agente": filas[0].nombre if filas else None, "abierto": abierto, "total_s": None if total is None else max(0.0, round(total)),
            "seg": tp.segmento if tp else None, "catg": tp.categoria if tp else None, "sub": tp.sub if tp else None,
            "llego": store.local(tp.llego).strftime("%H:%M") if tp and tp.llego else None, "movs": out}


# ---------------------------------------------------------------- conciliación con Tickets Diarios
def ayudas(camp: str, now: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
    """Agentes que pulsaron la manita («necesito ayuda») en un ticket que sigue abierto. El más viejo primero. Es lo que el supervisor ve flotando en su panel."""
    now = now or store.ahora()
    with contextlib.closing(store.sesion()) as s:
        filas = list(s.execute(select(Ticket).where(Ticket.campana == camp, Ticket.estado.in_(ABIERTOS), Ticket.ay.is_not(None)).order_by(Ticket.ay, Ticket.id)).scalars())
        return [{"tk": t.ticket, "num": t.num, "agente": t.nombre, "desde": store.local(t.ay).strftime("%I:%M %p").lstrip("0"),
                 "min": max(0, int((now - t.ay).total_seconds() // 60)), "clave": f"{t.id}-{int(t.ay.timestamp())}"} for t in filas]


def _reporte() -> Tuple[Dict[str, Tuple[str, str]], Optional[str]]:
    """{folio: (No. de empleado, fecha de inicio)} de Tickets Diarios, tal como lo dejó la última actualización del dash, y el último día con datos. ({}, None) si no hay."""
    try:
        from app.bitacora import overlay
        ruta = os.environ.get("PERIOD_DATA_PATH") or "/opt/dashboard-inovitz/backend/data/period_data.json"
        est = overlay.leer_estado(ruta)
    except Exception:                                                         # noqa: BLE001  (sin reporte no se concilia; nunca tumba la pantalla)
        return {}, None
    prod = est.get("prod") or {}
    out: Dict[str, Tuple[str, str]] = {}
    for g in ("res", "sin", "pend"):
        for folio, v in (prod.get(g) or {}).items():
            emp, fecha = (v[0], v[2]) if g == "pend" else (v[0], v[1])
            out[str(folio)] = (str(emp) if emp is not None else "", str(fecha)[:10])
    return out, est.get("ultimo_dia")


def _declarados_del_dia(filas: List[Any], h: str) -> List[str]:
    """Tickets distintos que la persona trabajó hoy (sin importar cuántas gestiones hizo en cada uno): los que tomó hoy o los que retomó hoy."""
    return sorted({t.ticket for t in filas if t.fecha == h or (t.cambio is not None and store._fecha_de(t.cambio) == h)})


def conciliar(num: str, declarados: List[str], rep: Dict[str, Tuple[str, str]], ultimo: Optional[str], h: str) -> Optional[Dict[str, Any]]:
    """Cuántos tickets atendió hoy contra los que trae Tickets Diarios (por No. de folio, no por gestiones). None si todavía no hay reporte."""
    if not rep:
        return None
    del_dia = {f for f, (e, d) in rep.items() if e == str(num) and d == h}
    al_dia = bool(ultimo and ultimo >= h)                                       # si el reporte aún no llega a hoy, lo que falte es «pendiente», no discrepancia
    decl = set(declarados)
    faltan = []
    for f in sorted(decl - del_dia):
        if f in rep:
            faltan.append({"tk": f, "tipo": "otro_agente" if rep[f][0] != str(num) else "otra_fecha", "fecha": rep[f][1]})
        else:
            faltan.append({"tk": f, "tipo": "no_esta" if al_dia else "pendiente"})
    sin = sorted(del_dia - decl) if al_dia else []
    ok = None if not al_dia else (not [x for x in faltan if x["tipo"] != "pendiente"] and not sin)
    return {"declarados": len(decl), "reporte": len(del_dia), "coinciden": len(decl & del_dia), "faltan": faltan, "sin_declarar": sin, "al_dia": al_dia, "al_corte": ultimo, "ok": ok}


# ---------------------------------------------------------------- lo que ve el agente
def _filas_del_agente(s: Any, num: str, fecha: str) -> List[Any]:
    return list(s.execute(select(Ticket).where(Ticket.num == num, or_(Ticket.fecha == fecha, Ticket.estado.in_(ABIERTOS))).order_by(Ticket.tomado, Ticket.id)).scalars())


def _ficha(t: Any, now: dt.datetime, tipo: Optional[Any] = None) -> Dict[str, Any]:
    return {"seg": tipo.segmento if tipo else None, "sub": tipo.sub if tipo else None, "catg": tipo.categoria if tipo else None, "llego": store.local(tipo.llego).strftime("%H:%M") if tipo and tipo.llego else None, "completo": _completo(tipo), "tk": t.ticket, "estado": t.estado, "ventana": round(_ventana(t, now), 1), "t0": round(store.minutos(t.t0), 2) if t.t0 else None,
            "trab": round(_trabajado(t, now), 1), "tomado": round(store.minutos(t.tomado), 2), "dia": t.fecha, "pc": t.pc is not None,
            "pc_min": None if t.pc is None else round((t.pc - t.tomado).total_seconds() / 60.0, 1), "ayuda": t.ay is not None, "ext": int(t.ext or 0),
            "fin": round(store.minutos(t.fin), 2) if t.fin else None}


def para_pantalla(camp: str, num: str, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Lo que la pantalla del agente necesita: si la función está activa para su campaña, los umbrales y SUS tickets (abiertos de cualquier día y los de hoy)."""
    now = now or store.ahora()
    if not activo(camp):
        return {"activo": False}
    p = params()
    with contextlib.closing(store.sesion()) as s:
        expirar(s, num, now)                                                # lo que ya se venció (p. ej. si cerró la pantalla) se marca antes de mostrarlo
        s.commit()
        filas = _filas_del_agente(s, num, store.hoy(now))
        tipos = _tipos_de(s, [t.id for t in filas])
        lista = [_ficha(t, now, tipos.get(t.id)) for t in filas]
    rep, ultimo = _reporte()
    with contextlib.closing(store.sesion()) as s:
        decl = _declarados_del_dia(_filas_del_agente(s, num, store.hoy(now)), store.hoy(now))
    return {"activo": True, "ambar": p["ambar"], "rojo": p["rojo"], "tope": p["tope"], "gracia": p["gracia"], "pc_meta": p["pc_meta"], "max": p["max"], "pide_tipo": CATALOGO_OBLIGA(),
            "trabajando": sum(1 for t in lista if t["estado"] == "trabajando"), "espera": sum(1 for t in lista if t["estado"] == "espera"),
            "sin_cerrar": sum(1 for t in lista if t["estado"] == "venc"), "lista": lista, "conc": conciliar(num, decl, rep, ultimo, store.hoy(now))}


# ---------------------------------------------------------------- panel del supervisor
def _pasan(minutos: List[float]) -> Dict[str, int]:
    n = len(minutos)
    return {str(c): (round(100 * sum(1 for m in minutos if m > c) / n) if n else 0) for c in CORTES}


def panel(camp: str, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    now = now or store.ahora()
    h = store.hoy(now)
    ahora_min = store.minutos(now)
    p = params()
    pl = roster.plantilla(camp)
    evs_por: Dict[str, List[Any]] = {}
    for e in store.eventos_de(camp, h, h):
        evs_por.setdefault(e.num, []).append(e)
    with contextlib.closing(store.sesion()) as s:
        expirar(s, None, now)
        s.commit()
        filas = list(s.execute(select(Ticket).where(Ticket.campana == camp, or_(Ticket.fecha == h, Ticket.estado.in_(ABIERTOS)))).scalars())
    tk_por: Dict[str, List[Any]] = {}
    for t in filas:
        tk_por.setdefault(t.num, []).append(t)
    nombres = {n: x["nombre"] for n, x in pl.items()}
    for n, lst in evs_por.items():
        nombres.setdefault(n, lst[-1].nombre)
    for n, lst in tk_por.items():
        nombres.setdefault(n, lst[0].nombre)
    agentes: List[Dict[str, Any]] = []
    rep, ultimo = _reporte()
    for num, nombre in nombres.items():
        evs = sorted(evs_por.get(num, []), key=lambda x: (x.ini, x.id))
        segs = store._segs(evs, now, vivo=True) if evs else []
        abierto = segs[-1] if segs and segs[-1]["b"] is None else None
        estado = abierto["s"] if abierto else ("off" if segs else None)
        mis = sorted(tk_por.get(num, []), key=lambda t: t.tomado)
        trab = [t for t in mis if t.estado == "trabajando"]
        hoy_t = [t for t in mis if t.fecha == h]
        fichas = []
        for t in sorted(trab, key=lambda x: -_trabajado(x, now)):
            m = _trabajado(t, now)                                          # el semáforo mide el tiempo TOTAL trabajado: dejarlo en espera y retomarlo no lo reinicia
            fichas.append({"tk": t.ticket, "min": round(m, 1), "ventana": round(_ventana(t, now), 1), "nivel": nivel(m, p), "ayuda": t.ay is not None, "ext": int(t.ext or 0),
                           "pc": t.pc is not None, "sin_pc": t.pc is None and (now - t.tomado).total_seconds() / 60.0 >= p["pc_meta"],
                           "pc_min": None if t.pc is None else round((t.pc - t.tomado).total_seconds() / 60.0, 1)})
        otros = [{"tk": t.ticket, "estado": t.estado, "min": round(_trabajado(t, now), 1), "pc": t.pc is not None} for t in mis if t.estado in ("espera", "venc")]
        peor = max(fichas, key=lambda f: f["min"]) if fichas else None
        a: Dict[str, Any] = {"num": num, "n": nombre, "tu": (pl.get(num) or {}).get("tu"), "mod": evs[-1].modo if evs else None, "estado": estado,
                             "estado_texto": store.NOMBRES.get(estado) if estado else None, "desde_min": round(ahora_min - abierto["a"], 1) if abierto else None,
                             "tickets": fichas, "otros": otros, "n_trab": len(trab), "n_espera": sum(1 for t in mis if t.estado == "espera"), "n_venc": sum(1 for t in mis if t.estado == "venc"),
                             "max": p["max"], "nivel": peor["nivel"] if peor else None, "aviso": False, "puede_tomar": None,
                             "hoy": {"tomados": len(hoy_t), "cerrados": sum(1 for t in hoy_t if t.estado == "cerrado"), "escalados": sum(1 for t in hoy_t if t.estado == "escalado")},
                             "rojos_2h": sum(1 for t in hoy_t if _trabajado(t, now) >= p["rojo"] and (now - t.tomado).total_seconds() <= 7200)}
        a["conc"] = conciliar(num, _declarados_del_dia(mis, h), rep, ultimo, h) if (mis or rep) else None
        if estado == "on":
            a["libre_min"] = a["desde_min"]
        if not p["observacion"] and fichas:
            ayuda = any(f["ayuda"] for f in fichas)
            a["aviso"] = bool(ayuda or (a["nivel"] == "rojo" and (p["aviso"] == "cada" or a["rojos_2h"] >= 2)))
        agentes.append(a)
    cand = [a for a in agentes if a["estado"] in ("on", "tkt") and a["n_trab"] < p["max"]]
    cand.sort(key=lambda a: (a["n_trab"], a["n_venc"], a["n_espera"], -(a.get("libre_min") or 0)))
    for i, a in enumerate(cand[:3], start=1):
        a["puede_tomar"] = i
    agentes.sort(key=lambda a: (0 if a["aviso"] else 1, 0 if a["nivel"] == "rojo" else 1 if a["nivel"] == "ambar" else 2, 0 if a["estado"] == "tkt" else (1 if a["estado"] == "on" else 2), a["n"].lower()))
    durs = [_trabajado(t, now) for t in filas if t.fecha == h]
    return {"activo": True, "hoy": h, "ahora": round(ahora_min, 2), "params": p,
            "tiles": {"libres": sum(1 for a in agentes if a["estado"] == "on"), "trabajando": sum(a["n_trab"] for a in agentes), "con_ticket": sum(1 for a in agentes if a["n_trab"]),
                      "apoyo": sum(1 for a in agentes if any(f["ayuda"] for f in a["tickets"]) or a["aviso"]), "sin_pc": sum(1 for a in agentes for f in a["tickets"] if f["sin_pc"]),
                      "en_espera": sum(a["n_espera"] for a in agentes),
                      "por_conciliar": sum(len([x for x in (a["conc"] or {}).get("faltan", []) if x["tipo"] != "pendiente"]) + len((a["conc"] or {}).get("sin_declarar", [])) for a in agentes
                                           if a["hoy"]["tomados"] or (a["conc"] or {}).get("sin_declarar"))},
            "agentes": agentes,
            "calibracion": {"hoy": {"n": len(durs), "pasan": _pasan(durs)}, "historico": HISTORICO, "cortes": list(CORTES)}}


# ---------------------------------------------------------------- ranking del equipo (parche 19.3.0)
PERIODOS = ("dia", "semana", "mes")


def _rango(periodo: str, hoy: str) -> Tuple[str, str, str]:
    d = dt.date.fromisoformat(hoy)
    if periodo == "semana":
        ini = d - dt.timedelta(days=d.weekday())
        return ini.isoformat(), hoy, "Esta semana"
    if periodo == "mes":
        return d.replace(day=1).isoformat(), hoy, "Este mes"
    return hoy, hoy, "Hoy"


def ranking(camp: str, periodo: str = "dia", now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Quién ha atendido más tickets en el periodo (día, semana o mes en curso), con su número de pendientes. Un ticket cuenta como atendido desde que el agente lo toma;
    si lo retoma o lo renueva sigue siendo uno. Pendientes = sus tickets de ese periodo que están en espera o escalados."""
    if periodo not in PERIODOS:
        periodo = "dia"
    now = now or store.ahora()
    ini, fin, etq = _rango(periodo, store.hoy(now))
    with contextlib.closing(store.sesion()) as s:
        filas = list(s.execute(select(Ticket).where(Ticket.campana == camp, Ticket.fecha >= ini, Ticket.fecha <= fin)).scalars())
    pl = roster.plantilla(camp)
    nombres = {n: x["nombre"] for n, x in pl.items()}
    por: Dict[str, Dict[str, Any]] = {}
    for t in filas:
        nombres.setdefault(t.num, t.nombre)
        a = por.setdefault(t.num, {"tk": {}, "cer": set(), "pen": set()})
        a["tk"][t.ticket] = 1
        if t.estado == "cerrado":
            a["cer"].add(t.ticket)
        elif t.estado in ("espera", "escalado"):
            a["pen"].add(t.ticket)
    rows: List[Dict[str, Any]] = []
    for num, nombre in nombres.items():
        a = por.get(num)
        rows.append({"num": num, "n": nombre, "tomados": len(a["tk"]) if a else 0, "cerrados": len(a["cer"]) if a else 0, "pendientes": len(a["pen"]) if a else 0})
    rows.sort(key=lambda r: (-r["tomados"], -r["cerrados"], r["n"].lower()))
    pos, prev = 0, None
    for i, r in enumerate(rows, start=1):
        if (r["tomados"], r["cerrados"]) != prev:
            pos, prev = i, (r["tomados"], r["cerrados"])
        r["pos"] = pos
    return {"activo": True, "periodo": periodo, "etq": etq, "desde": ini, "hasta": fin, "actualizado": now.isoformat(timespec="seconds"),
            "total": {"tomados": sum(r["tomados"] for r in rows), "cerrados": sum(r["cerrados"] for r in rows), "pendientes": sum(r["pendientes"] for r in rows)},
            "agentes": rows}
