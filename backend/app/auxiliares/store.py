"""
Auxiliares (checador Inovitz): estados del agente durante su jornada, en base de datos (SQLAlchemy).

Misma base que las guardias (EVIDENCIA_DB_URL; sin ella, un SQLite en <ASISTENCIA_DATA_DIR>/guardias.db). Las tablas se crean solas (create_all) o con
sql/04_auxiliares.sql. Una sola tabla, `aux_evento`: una fila por tramo de tiempo en un estado (En línea, Comida, Personal, Retro supervisor, Capacitación,
Reunión, RH, Problemas técnicos). «Sin conexión» no se guarda: es el hueco entre tramos dentro del horario.

Reglas:
  - Un solo tramo abierto por persona (fin = NULL). Cambiar de estado cierra el abierto y abre el nuevo.
  - Comida: una vez al día (un tramo de comida ya cerrado impide otro).
  - Desayuno: DESAYUNO_MIN (15) minutos al día, en uno o varios tramos; se agota al sumarlos (no antes).
  - Latido cada minuto mientras la pantalla está abierta. Si pasan más de GAP_SEG sin latido, el tramo se corta en el último latido (queda «sin conexión»)
    y al volver se abre otro del mismo estado.
  - Un tramo abierto de un día anterior se cierra solo (en su último latido).
  - Site exige la checada del biométrico de hoy (AUXILIARES_SITE_EXIGE_CHECADA=0 lo apaga). En Site la salida es la checada: no hay botón de salida.
Horas: UTC sin zona en la base; fecha = día local CDMX del inicio. Nada de esto sanciona: los avisos son de consulta para el supervisor.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
import threading
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import CheckConstraint, Column, DateTime, Float, Integer, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.asistencia import store as astore

TZ = ZoneInfo("America/Mexico_City")
ESTADOS = ("on", "com", "des", "per", "ret", "cap", "reu", "rh", "tec", "tkt", "fac")
AUX = ESTADOS[1:]
NOMBRES = {"on": "En línea", "com": "Comida", "des": "Desayuno", "per": "Personal", "ret": "Retro supervisor", "cap": "Capacitación", "reu": "Reunión", "rh": "RH", "tec": "Problemas técnicos", "tkt": "Con ticket", "fac": "Trabajando"}
MODOS = ("home", "ofi")
GAP_SEG = int(os.environ.get("AUXILIARES_GAP_SEG", "180"))      # sin latido por más de esto: sin conexión


def _min_env(nombre: str, defecto: int) -> int:
    try:
        v = int(os.environ.get(nombre, "") or defecto)
    except ValueError:
        return defecto
    return v if v > 0 else defecto


DESAYUNO_MIN = _min_env("AUXILIARES_LIM_DESAYUNO", 15)             # minutos de desayuno por día (se pueden tomar en varios tramos hasta completarlos)
GAP_AUSENTE_SEG = int(os.environ.get("AUXILIARES_GAP_AUSENTE_SEG", "7200"))   # en Comida, Personal y demás auxiliares el agente se fue de su lugar y bloquea o suspende el equipo: ese hueco sin latidos
                                                                            # sigue contando como el auxiliar hasta este tope (2 h); pasado el tope se corta como antes


def _tope_hueco(estado: str) -> int:
    """Cuántos segundos sin latido aguanta un tramo antes de cortarse: «En línea» corta a los GAP_SEG (sin señal = sin conexión); un auxiliar declarado aguanta más."""
    return GAP_SEG if estado in ("on", "tkt", "fac") else max(GAP_SEG, GAP_AUSENTE_SEG)           # «Con ticket» es trabajo activo: sin latido se corta como «En línea»


class Conflicto(Exception):
    """Algo que el agente puede corregir (mensaje para la persona)."""


class Base(DeclarativeBase):
    pass


def _lista_sql(vals) -> str:
    return ", ".join("'%s'" % v for v in vals)


class Evento(Base):
    __tablename__ = "aux_evento"
    # parche 19.0.3: los CHECK de producción deben traer TODOS los estados de ESTADOS (el 19.0 sumó «des» y el 19.0.x «tkt» / «fac» sin tocar la base). Aquí se declaran para que
    # también SQLite los haga cumplir en las pruebas; en producción los crea/actualiza `sql/10_aux_evento_estados.sql`.
    __table_args__ = (CheckConstraint("estado IN (%s)" % _lista_sql(ESTADOS), name="aux_evento_estado_check"),
                      CheckConstraint("modo IN (%s)" % _lista_sql(MODOS), name="aux_evento_modo_check"))
    id = Column(Integer, primary_key=True, autoincrement=True)
    campana = Column(String(40), nullable=False, index=True)
    num = Column(String(40), nullable=False, index=True)             # No. de Empleado
    nombre = Column(String(200), nullable=False)
    fecha = Column(String(10), nullable=False, index=True)            # AAAA-MM-DD (día local del inicio)
    estado = Column(String(4), nullable=False)                        # on | com | des | per | ret | cap | reu | rh | tec | tkt | fac
    modo = Column(String(4), nullable=False)                          # home | ofi (modalidad ese día)
    ini = Column(DateTime, nullable=False)                            # UTC
    fin = Column(DateTime, nullable=True)                             # UTC; NULL = abierto
    latido = Column(DateTime, nullable=False)                         # UTC, última señal de la pantalla
    nota = Column(String(300), nullable=True)                         # p. ej. el problema técnico que describió el agente
    origen = Column(String(10), nullable=False, default="agente")     # agente | auto (cierre del sistema) | corte (se cortó por falta de latido)


class Ticket(Base):
    """Un ticket que el agente declaró trabajar (parche 18.30). Puede tener varios a la vez (hasta `max` simultáneos); cada uno con su estado y su reloj."""
    __tablename__ = "aux_ticket"
    id = Column(Integer, primary_key=True, autoincrement=True)
    campana = Column(String(40), nullable=False, index=True)
    num = Column(String(40), nullable=False, index=True)              # No. de Empleado
    nombre = Column(String(200), nullable=False)
    fecha = Column(String(10), nullable=False, index=True)            # AAAA-MM-DD (día local en que lo tomó)
    ticket = Column(String(20), nullable=False, index=True)           # número del ticket (Conekta/Zendesk)
    estado = Column(String(12), nullable=False, index=True)           # trabajando | espera | escalado | cerrado | venc (se pasó de la ventana sin cerrar)
    tomado = Column(DateTime, nullable=False)                         # UTC, cuando lo tomó
    t0 = Column(DateTime, nullable=True)                              # UTC, inicio de la ventana de trabajo actual (solo «trabajando»)
    trab_s = Column(Float, nullable=False, default=0.0)               # segundos ya trabajados (sin contar la ventana actual)
    pc = Column(DateTime, nullable=True)                              # UTC, primer contacto con el cliente
    ay = Column(DateTime, nullable=True)                              # UTC, cuando pidió ayuda
    ext = Column(Integer, nullable=False, default=0)                  # veces que renovó la ventana
    fin = Column(DateTime, nullable=True)                             # UTC, cuando lo cerró o escaló
    cambio = Column(DateTime, nullable=False)                         # UTC, último cambio de estado


class TicketTipo(Base):
    """Tipo del ticket (parche 19.0.8): la categoría y la subcategoría de cierre de la bitácora que el agente elige al tomarlo. Tabla aparte para que se cree sola."""
    __tablename__ = "aux_ticket_tipo"
    ticket_id = Column(Integer, primary_key=True)                     # aux_ticket.id
    campana = Column(String(40), nullable=False, index=True)
    categoria = Column(String(120), nullable=True)
    sub = Column(String(300), nullable=True)
    segmento = Column(String(12), nullable=True)                      # SMB | Enterprise
    llego = Column(DateTime, nullable=True)                           # UTC, hora en que llegó el ticket (la captura el agente; con ella se mide cuánto tardó en tomarlo)
    puesto = Column(DateTime, nullable=False)                         # UTC, cuando se eligió o se cambió


class TicketMov(Base):
    """Historial de movimientos de cada ticket (parche 19.0.8): quién lo tomó, qué datos registró, cómo lo movió y qué comentó. Lo ven los agentes de la campaña."""
    __tablename__ = "aux_ticket_mov"
    id = Column(Integer, primary_key=True, autoincrement=True)
    campana = Column(String(40), nullable=False, index=True)
    ticket = Column(String(20), nullable=False, index=True)           # número del ticket
    num = Column(String(40), nullable=False)
    nombre = Column(String(200), nullable=False)
    cuando = Column(DateTime, nullable=False)                         # UTC
    accion = Column(String(20), nullable=False)
    detalle = Column(String(1200), nullable=True)


_lock = threading.Lock()
_engines: Dict[str, Any] = {}


def _url() -> str:
    return os.environ.get("EVIDENCIA_DB_URL") or ("sqlite:///" + os.path.join(astore.data_dir(), "guardias.db"))


def sesion() -> Session:
    url = _url()
    with _lock:
        eng = _engines.get(url)
        if eng is None:
            kw = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {"pool_pre_ping": True}
            eng = create_engine(url, **kw)
            Base.metadata.create_all(eng)
            _engines[url] = eng
    return sessionmaker(eng, expire_on_commit=False)()


def reset_engines() -> None:                         # solo pruebas
    with _lock:
        for e in _engines.values():
            e.dispose()
        _engines.clear()


# ---------------------------------------------------------------- reloj
def ahora() -> dt.datetime:
    """UTC sin zona (como se guarda). Aparte para poder fijar la hora en pruebas."""
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def local(t: dt.datetime) -> dt.datetime:
    return t.replace(tzinfo=dt.timezone.utc).astimezone(TZ)


def hoy(now: Optional[dt.datetime] = None) -> str:
    return local(now or ahora()).date().isoformat()


def minutos(t: dt.datetime) -> float:
    """Minutos desde la medianoche local (CDMX) del día de `t`."""
    l = local(t)
    return l.hour * 60 + l.minute + l.second / 60.0


def _fecha_de(t: dt.datetime) -> str:
    return local(t).date().isoformat()


# ---------------------------------------------------------------- escritura
def _abierto(s: Session, num: str) -> Optional[Evento]:
    return s.execute(select(Evento).where(Evento.num == num, Evento.fin.is_(None)).order_by(Evento.id.desc())).scalars().first()


def _cierra(ev: Evento, fin: dt.datetime, origen: Optional[str] = None) -> None:
    ev.fin = max(fin, ev.ini)
    if origen:
        ev.origen = origen


def _repara(s: Session, num: str, now: dt.datetime) -> Optional[Evento]:
    """Deja bien el tramo abierto de esa persona: lo de días anteriores se cierra en su último latido; un hueco largo de hoy corta el tramo en el último latido
    y abre otro del mismo estado desde ahora (el hueco queda como «sin conexión»). Devuelve el tramo abierto vigente (o None)."""
    ev = _abierto(s, num)
    if not ev:
        return None
    if ev.fecha != hoy(now):
        _cierra(ev, ev.latido, "auto")
        s.flush()
        return None
    if ev.estado == "tkt":                                                  # parche 18.30: «Con ticket» dura mientras haya tickets «trabajando» (ver app/auxiliares/tickets.py)
        from app.auxiliares import tickets
        resta, cuando = tickets.expirar(s, ev.num, now)
        if resta == 0:
            viejo = (now - ev.latido).total_seconds() > GAP_SEG
            fin = ev.latido if viejo else min(now, cuando or now)
            _cierra(ev, fin, "corte" if viejo else "auto")
            nuevo = Evento(campana=ev.campana, num=ev.num, nombre=ev.nombre, fecha=ev.fecha, estado="on", modo=ev.modo, ini=now if viejo else fin, latido=now if viejo else ev.latido, origen="auto")
            s.add(nuevo)
            s.flush()
            return nuevo
    if (now - ev.latido).total_seconds() > _tope_hueco(ev.estado):
        _cierra(ev, ev.latido, "corte")
        # una factura abierta que se quedó sin señal no se «retoma» sola: el agente vuelve a «En línea» y, al regresar, la factura se le restaura para que la termine
        nuevo = Evento(campana=ev.campana, num=ev.num, nombre=ev.nombre, fecha=ev.fecha, estado=("on" if ev.estado == "fac" else ev.estado), modo=ev.modo, ini=now, latido=now, nota=ev.nota, origen="agente")
        s.add(nuevo)
        s.flush()
        return nuevo
    return ev


def desayuno_usado(s: Session, num: str, fecha: str) -> bool:
    """El desayuno es de DESAYUNO_MIN minutos al día, repartibles en varios tramos: se agota cuando ya sumó ese tiempo (un toque por error no lo gasta)."""
    tramos = s.execute(select(Evento.ini, Evento.fin).where(Evento.num == num, Evento.fecha == fecha, Evento.estado == "des", Evento.fin.is_not(None))).all()
    return sum((fin - ini).total_seconds() for ini, fin in tramos) / 60.0 >= DESAYUNO_MIN


def comida_usada(s: Session, num: str, fecha: str) -> bool:
    return s.execute(select(Evento.id).where(Evento.num == num, Evento.fecha == fecha, Evento.estado == "com", Evento.fin.is_not(None))).first() is not None


def iniciar(campana: str, num: str, nombre: str, modo: str, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """El agente empieza (o retoma) su jornada: abre «En línea» en la modalidad elegida. Site exige su checada de hoy."""
    now = now or ahora()
    if modo not in MODOS:
        raise Conflicto("Elige si hoy trabajas en Site o en Home office.")
    if modo == "ofi" and exige_checada(num) and checada(num, hoy(now)) is None:
        raise Conflicto("Todavía no vemos tu checada de hoy en el biométrico. Si ya checaste, espera un par de minutos y vuelve a intentar.")
    with contextlib.closing(sesion()) as s:
        ab = _abierto(s, num)
        if ab is not None and ab.fecha == hoy(now) and ab.modo != modo:
            # parche 19.0.5: el mismo día puede haber dos tramos, uno presencial y otro remoto (salió de la oficina y se conecta en casa por la tarde, o al revés).
            if ab.modo == "home" and (now - ab.latido).total_seconds() <= _tope_hueco(ab.estado):
                raise Conflicto("Tu sesión de Home office sigue abierta: finalízala antes de entrar a Site.")
            _cierra(ab, ab.latido, "corte")                                 # el tramo anterior termina en su último latido
            s.flush()
        ev = _repara(s, num, now)
        if ev:
            if ev.modo != modo:
                raise Conflicto("Hoy ya iniciaste en " + ("Home office" if ev.modo == "home" else "Site") + ". Para cambiarlo avisa a tu supervisor.")
            ev.latido = now
        else:
            s.add(Evento(campana=campana, num=num, nombre=nombre, fecha=hoy(now), estado="on", modo=modo, ini=now, latido=now))
        s.commit()
    return dia_de(num, hoy(now), now)


def cambiar(num: str, estado: str, nota: Optional[str] = None, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    now = now or ahora()
    if estado not in ESTADOS:
        raise Conflicto("Ese estado no existe.")
    with contextlib.closing(sesion()) as s:
        ev = _repara(s, num, now)
        if not ev:
            raise Conflicto("Primero inicia tu jornada.")
        if ev.estado != estado:
            if estado == "com" and comida_usada(s, num, ev.fecha):
                raise Conflicto("Ya usaste tu comida hoy.")
            if estado == "des" and desayuno_usado(s, num, ev.fecha):
                raise Conflicto(f"Ya usaste tus {DESAYUNO_MIN} minutos de desayuno hoy.")
            _cierra(ev, now)
            s.add(Evento(campana=ev.campana, num=num, nombre=ev.nombre, fecha=ev.fecha, estado=estado, modo=ev.modo, ini=now, latido=now,
                         nota=((nota or "").strip()[:300] or None) if estado in ("tec", "tkt") else None))
        elif estado == "tec" and nota is not None:
            ev.nota = (nota.strip()[:300] or None)
            ev.latido = now
        s.commit()
    return dia_de(num, hoy(now), now)


def salir(num: str, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    now = now or ahora()
    with contextlib.closing(sesion()) as s:
        ev = _repara(s, num, now)
        if not ev:
            raise Conflicto("No tienes una jornada abierta.")
        if ev.modo == "ofi":
            raise Conflicto("En Site tu salida es tu checada en el biométrico: aquí no se registra.")
        _cierra(ev, now)
        s.commit()
    return dia_de(num, hoy(now), now)


def latido(num: str, now: Optional[dt.datetime] = None) -> bool:
    """La pantalla sigue abierta. False si no hay jornada abierta."""
    now = now or ahora()
    with contextlib.closing(sesion()) as s:
        ev = _repara(s, num, now)
        if not ev:
            return False
        ev.latido = now
        s.commit()
    return True


# ---------------------------------------------------------------- lectura
def _segs(evs: List[Evento], now: dt.datetime, vivo: bool) -> List[Dict[str, Any]]:
    """Tramos en minutos locales {s, a, b, nota}. Un tramo abierto de hoy con latido viejo se muestra cortado en el último latido."""
    out = []
    for e in sorted(evs, key=lambda x: (x.ini, x.id)):
        if e.fin is not None:
            b: Optional[float] = minutos(e.fin) if _fecha_de(e.fin) == e.fecha else 24 * 60.0
        elif vivo and (now - e.latido).total_seconds() <= _tope_hueco(e.estado):
            b = None
        else:
            b = minutos(e.latido) if _fecha_de(e.latido) == e.fecha else 24 * 60.0
        a = minutos(e.ini)
        if b is not None and b <= a:
            continue
        out.append({"s": e.estado, "a": round(a, 2), "b": None if b is None else round(b, 2), "nota": e.nota or None})
    return out


def eventos_de(campana: str, desde: str, hasta: str) -> List[Evento]:
    with contextlib.closing(sesion()) as s:
        return list(s.execute(select(Evento).where(Evento.campana == campana, Evento.fecha >= desde, Evento.fecha <= hasta).order_by(Evento.ini, Evento.id)).scalars())


def dias(campana: str, desde: str, hasta: str, now: Optional[dt.datetime] = None) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """{fecha: {num: {nombre, mod, segs}}} para un rango de fechas."""
    now = now or ahora()
    h = hoy(now)
    por: Dict[str, Dict[str, List[Evento]]] = {}
    for e in eventos_de(campana, desde, hasta):
        por.setdefault(e.fecha, {}).setdefault(e.num, []).append(e)
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for f, d in por.items():
        out[f] = {}
        for num, evs in d.items():
            last = sorted(evs, key=lambda x: (x.ini, x.id))[-1]
            out[f][num] = {"nombre": last.nombre, "mod": last.modo, "segs": _segs(evs, now, vivo=(f == h))}
    return out


def dia_de(num: str, fecha: str, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Lo que ve el propio agente: sus tramos de hoy y el estado actual."""
    now = now or ahora()
    with contextlib.closing(sesion()) as s:
        evs = list(s.execute(select(Evento).where(Evento.num == num, Evento.fecha == fecha).order_by(Evento.ini, Evento.id)).scalars())
    segs = _segs(evs, now, vivo=(fecha == hoy(now)))
    abierto = segs[-1] if segs and segs[-1]["b"] is None else None
    return {"fecha": fecha, "mod": evs[-1].modo if evs else None, "segs": segs, "estado": abierto["s"] if abierto else ("off" if segs else None),
            "desde": abierto["a"] if abierto else None, "nota": abierto.get("nota") if abierto else None,
            "comida_usada": any(g["s"] == "com" and g["b"] is not None for g in segs), "desayuno_usado": sum(g["b"] - g["a"] for g in segs if g["s"] == "des" and g["b"] is not None) >= DESAYUNO_MIN, "ahora": round(minutos(now), 2)}


def campana_de(num: str) -> str:
    """Campaña de una persona: la dada de alta desde el dashboard («Nueva campaña») o, si no, la de siempre."""
    base = os.environ.get("GUARDIA_CAMPANA", "conekta")
    try:
        from app.campanas import store as camp
        return camp.campana_de(num) or base
    except Exception:                                                         # noqa: BLE001
        return base


def exige_checada(num: str) -> bool:
    """Site exige la checada del biométrico en toda campaña donde el biométrico se sincroniza (la de siempre y las dadas de alta desde el dashboard).
    AUXILIARES_SITE_EXIGE_CHECADA=0 lo apaga en todas."""
    if os.environ.get("AUXILIARES_SITE_EXIGE_CHECADA", "1") == "0":
        return False
    camp = campana_de(num)
    if camp == os.environ.get("GUARDIA_CAMPANA", "conekta"):
        return True
    try:
        from app.checadas import sync
        return camp in sync.campanas()
    except Exception:                                                         # noqa: BLE001
        return False


def checada(num: str, fecha: str) -> Optional[int]:
    """Primera checada (minutos) de esa persona ese día en el biométrico (caché de la última sincronización); None si no hay."""
    from app.checadas import store as cstore
    try:
        c = cstore.load_cache(campana_de(num)) or {}
    except Exception:                                                         # noqa: BLE001
        return None
    ps = ((c.get("finde") or {}).get(fecha) or {}).get("p") or {}
    if ps.get(num):
        return ps[num][0]
    h = c.get("hoy") or {}
    if h.get("fecha") == fecha and (h.get("p") or {}).get(num):
        return h["p"][num][0]
    e = ((c.get("days") or {}).get(num) or {}).get(fecha, {}).get("e")
    return e if isinstance(e, int) else None
