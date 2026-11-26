"""
Registro de guardias de fin de semana + evidencia (foto y ubicación), en base de datos (SQLAlchemy).

Base: variable EVIDENCIA_DB_URL (ej. 'postgresql+psycopg2://usuario:clave@host/db', 'mysql+pymysql://...'). Sin ella usa un archivo SQLite
(<ASISTENCIA_DATA_DIR>/guardias.db) para que funcione desde el primer día; el paquete crea las tablas solo (create_all).
Tablas:
  guardia_registro   una fila por persona (No. de Empleado) y día: entrada, salida, último latido, corrección del supervisor
  guardia_cuenta     acceso local del agente (No. de Empleado + contraseña con hash, estado, bloqueos); ver cuentas.py
  guardia_evidencia  una fila por evidencia (entrada / salida / reto1 / reto2): foto JPEG, coordenadas, precisión, IP, navegador
  guardia_pausa      una fila por tiempo de comida o personal del agente (inicio, fin); sin foto ni ubicación; ver pausas.py
*** La foto y la ubicación son datos personales sensibles: la base debe tener acceso restringido (solo TI) y ninguna ruta del dashboard
devuelve la foto: el dashboard solo recibe "foto ✓ / ubicación ✓". ***
Horas: todo en hora de CDMX. fecha = día local de la entrada; entrada/salida/ping se guardan en UTC (sin zona) y se convierten al leer.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import threading
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import (Boolean, Column, DateTime, Float, ForeignKey, Integer, LargeBinary, String, UniqueConstraint, create_engine, func, or_, select, update)
from sqlalchemy.dialects import mssql, mysql
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.asistencia import store as astore

import logging
log = logging.getLogger("guardia.store")
TZ = ZoneInfo("America/Mexico_City")
COMIDA = 60                      # 1 h de comida que se descuenta siempre (misma regla que las horas extra de entre semana)
PING_VIVO_SEG = 15 * 60          # sin latido por más de 15 min: ya no se muestra "en turno"; si nunca cierra, la salida estimada es el último latido
REANUDA_SEG = 120 * 60           # un latido o un cierre manual todavía se aceptan si el hueco es menor (equipo suspendido en la comida); más que eso: la revisa el supervisor
MAX_FOTO_BYTES = 600_000


class Base(DeclarativeBase):
    pass


class Registro(Base):
    __tablename__ = "guardia_registro"
    __table_args__ = (UniqueConstraint("num", "fecha", name="uq_guardia_num_fecha"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    num = Column(String(40), nullable=False, index=True)             # No. de Empleado (hoja Agentes)
    nombre = Column(String(200), nullable=False)
    fecha = Column(String(10), nullable=False, index=True)            # AAAA-MM-DD (día local de la entrada)
    entrada = Column(DateTime, nullable=False)                          # UTC
    salida = Column(DateTime, nullable=True)                            # UTC; None = sin cierre manual
    ping = Column(DateTime, nullable=False)                             # UTC, último latido
    corr_e = Column(Integer, nullable=True)                             # corrección del supervisor, minutos desde medianoche (CDMX)
    corr_s = Column(Integer, nullable=True)
    corr_by = Column(String(200), nullable=True)
    corr_at = Column(DateTime, nullable=True)


class Evidencia(Base):
    __tablename__ = "guardia_evidencia"
    id = Column(Integer, primary_key=True, autoincrement=True)
    registro_id = Column(Integer, ForeignKey("guardia_registro.id"), nullable=False, index=True)
    tipo = Column(String(10), nullable=False)                           # 'entrada' | 'salida'
    foto = Column(LargeBinary().with_variant(mysql.MEDIUMBLOB(), "mysql", "mariadb").with_variant(mssql.VARBINARY("max"), "mssql"), nullable=True)   # JPEG (MEDIUMBLOB en MySQL: el BLOB normal solo guarda 64 KB)
    foto_mime = Column(String(40), nullable=True)
    lat = Column(Float, nullable=True)
    lon = Column(Float, nullable=True)
    precision_m = Column(Float, nullable=True)
    capturado = Column(DateTime, nullable=False)                        # UTC (reloj del servidor)
    ip = Column(String(64), nullable=True)                              # ya no se llena (el sitio está detrás de un proxy y la IP no es la del agente); se conserva la columna
    agente = Column(String(300), nullable=True)                         # user-agent del navegador
    foto_ok = Column(Boolean, nullable=False, default=False)
    ubic_ok = Column(Boolean, nullable=False, default=False)


class Pausa(Base):
    __tablename__ = "guardia_pausa"
    id = Column(Integer, primary_key=True, autoincrement=True)
    registro_id = Column(Integer, ForeignKey("guardia_registro.id"), nullable=False, index=True)
    tipo = Column(String(10), nullable=False)                           # 'comida' (una vez por jornada) | 'personal' (las veces que haga falta)
    inicio = Column(DateTime, nullable=False)                           # UTC
    fin = Column(DateTime, nullable=True)                               # UTC; None = en curso (o sin cierre si la jornada ya terminó)
    auto = Column(Boolean, nullable=False, default=False)               # True: la cerró el sistema (el agente terminó su jornada sin cerrarla)


class Cuenta(Base):
    __tablename__ = "guardia_cuenta"
    num = Column(String(40), primary_key=True)                          # No. de Empleado
    nombre = Column(String(200), nullable=False)                        # nombre canónico de la hoja Agentes
    pass_hash = Column(String(300), nullable=False)                     # scrypt$n$r$p$sal$hash (nunca la contraseña)
    estado = Column(String(12), nullable=False, default="pendiente")    # pendiente | activa | bloqueada | baja
    intentos = Column(Integer, nullable=False, default=0)               # fallidos seguidos
    bloqueo_hasta = Column(DateTime, nullable=True)                     # bloqueo temporal (UTC)
    debe_cambiar = Column(Boolean, nullable=False, default=False)       # contraseña temporal puesta por Dirección
    creada = Column(DateTime, nullable=False)
    aprobada_por = Column(String(200), nullable=True)
    aprobada_at = Column(DateTime, nullable=True)
    ultimo_acceso = Column(DateTime, nullable=True)


class ResetSolicitud(Base):
    """Contraseña nueva que pidió el propio agente (olvidó la suya): queda guardada con hash y NO sirve hasta que Dirección la apruebe."""
    __tablename__ = "guardia_reset"
    num = Column(String(40), primary_key=True)
    pass_hash = Column(String(300), nullable=False)
    creada = Column(DateTime, nullable=False)


_lock = threading.Lock()
_engines: Dict[str, Any] = {}


def _url() -> str:
    u = os.environ.get("EVIDENCIA_DB_URL")
    if u:
        return u
    return "sqlite:///" + os.path.join(astore.data_dir(), "guardias.db")


def sesion() -> Session:
    url = _url()
    with _lock:
        eng = _engines.get(url)
        if eng is None:
            kw = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {"pool_pre_ping": True}
            eng = create_engine(url, **kw)
            Base.metadata.create_all(eng)
            if url.startswith("sqlite") and url != "sqlite://":
                try:
                    os.chmod(url.replace("sqlite:///", "", 1), 0o600)
                except OSError:
                    pass
            _engines[url] = eng
    return sessionmaker(eng, expire_on_commit=False)()


def reset_engines() -> None:                         # solo pruebas
    with _lock:
        for e in _engines.values():
            e.dispose()
        _engines.clear()


# ---------------------------------------------------------------- reloj
def ahora() -> dt.datetime:
    """UTC sin zona (como se guarda). Función aparte para poder fijar la hora en las pruebas."""
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def local(t: dt.datetime) -> dt.datetime:
    return t.replace(tzinfo=dt.timezone.utc).astimezone(TZ)


def hoy_local(now: Optional[dt.datetime] = None) -> dt.date:
    return local(now or ahora()).date()


def modo_prueba() -> bool:
    """Solo para pruebas de instalación: GUARDIA_PRUEBA_TODOS_LOS_DIAS=1 permite registrar cualquier día de la semana. Apagar en producción."""
    return os.environ.get("GUARDIA_PRUEBA_TODOS_LOS_DIAS", "").strip().lower() in ("1", "true", "si", "sí", "yes")


DEMO_POR_OMISION = ""      # 3-nov-2026 (Jeremy): ya no hay cuenta de demostración por omisión; el registro de guardia y la asistencia funcionan en producción. Para una demostración puntual: GUARDIA_DEMO_NUMS="91304"


def demo_nums() -> set:
    """Cuentas de demostración: por omisión NINGUNA (desde el 3-nov-2026). Solo si se define GUARDIA_DEMO_NUMS="91304" (varios con coma) esa cuenta puede registrar
    entrada y salida CUALQUIER día, las veces que haga falta (una nueva entrada reinicia el día) y, entre semana, su registro sustituye las horas del biométrico
    en el dash. GUARDIA_DEMO_NUMS="ninguno" también la apaga."""
    raw = os.environ.get("GUARDIA_DEMO_NUMS", "").strip()
    if not raw:
        raw = DEMO_POR_OMISION
    return {x.strip() for x in re.split(r"[,\s;]+", raw) if x.strip() and x.strip().lower() != "ninguno"}


def es_demo(num: Optional[str]) -> bool:
    return bool(num) and str(num).strip() in demo_nums()


def es_fin_de_semana(d: dt.date, num: Optional[str] = None) -> bool:
    return d.weekday() >= 5 or modo_prueba() or es_demo(num)


def _min(t: dt.datetime) -> int:
    l = local(t)
    return l.hour * 60 + l.minute


def horas_min(e: Optional[int], s: Optional[int]) -> int:
    """Minutos trabajados: salida − entrada − 1 h de comida. 0 si falta algo o no es positivo."""
    if e is None or s is None or s <= e:
        return 0
    return max(0, (s - e) - COMIDA)


# ---------------------------------------------------------------- escritura
class Conflicto(Exception):
    """Regla de negocio que impide la operación; el mensaje se muestra tal cual a la persona."""


def _evidencia(tipo: str, reg_id: int, foto: Optional[bytes], mime: Optional[str], lat, lon, prec, ip, ua, now) -> Evidencia:
    return Evidencia(registro_id=reg_id, tipo=tipo, foto=foto, foto_mime=mime, lat=lat, lon=lon, precision_m=prec, capturado=now,
                     ip=(ip or "")[:64] or None, agente=(ua or "")[:300] or None, foto_ok=bool(foto), ubic_ok=lat is not None and lon is not None)


def registrar_entrada(num: str, nombre: str, foto: bytes, mime: str, lat: float, lon: float, prec: Optional[float], ip: str, ua: str,
                      now: Optional[dt.datetime] = None, entre_semana: bool = False) -> Dict[str, Any]:
    """`entre_semana=True` solo lo pasa Auxiliares (jornada Home office, cualquier día): usa el mismo registro, la misma evidencia y las mismas
    verificaciones aleatorias que la guardia; /api/guardia/entrada nunca lo pasa, así que la pantalla de guardia sigue siendo solo de fin de semana."""
    now = now or ahora()
    hoy = hoy_local(now)
    if not entre_semana and not es_fin_de_semana(hoy, num):
        raise Conflicto("El registro de guardia solo está disponible sábados y domingos.")
    if es_demo(num):                                       # cuenta de demostración: cada entrada reinicia el registro del día para poder repetir la demo
        try:
            eliminar_registro(num, hoy.isoformat())
        except Exception as e:                             # noqa: BLE001  (p. ej. el usuario de la base no tiene permiso DELETE)
            raise Conflicto("No se pudo reiniciar el registro de demostración de hoy; pide a TI que lo borre.") from e
    with sesion() as s:
        r = s.execute(select(Registro).where(Registro.num == num, Registro.fecha == hoy.isoformat())).scalar_one_or_none()
        if r is not None:
            raise Conflicto("Ya registraste tu entrada de hoy.")
        r = Registro(num=num, nombre=nombre, fecha=hoy.isoformat(), entrada=now, ping=now)
        s.add(r)
        s.flush()
        s.add(_evidencia("entrada", r.id, foto, mime, lat, lon, prec, ip, ua, now))
        s.commit()
        return _fila(s, r, now)


def latido(num: str, now: Optional[dt.datetime] = None) -> Optional[Dict[str, Any]]:
    now = now or ahora()
    with sesion() as s:
        r = s.execute(select(Registro).where(Registro.num == num, Registro.fecha == hoy_local(now).isoformat())).scalar_one_or_none()
        if r is None:
            return None
        if r.salida is None and ((now - r.ping).total_seconds() <= REANUDA_SEG or alcanzable(num)):      # un hueco largo ya no "revive" la sesión (salvo que tenga avisos activos: pudo cerrar la pestaña): la salida queda en el último latido
            r.ping = now
            s.commit()
        return _fila(s, r, now)


def registrar_salida(num: str, foto: bytes, mime: str, lat: float, lon: float, prec: Optional[float], ip: str, ua: str,
                     now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    now = now or ahora()
    with sesion() as s:
        # el cierre se hace sobre el registro de HOY; si la jornada cruzó la medianoche, sobre el último abierto de ayer
        hoy = hoy_local(now)
        regs = s.execute(select(Registro).where(Registro.num == num, Registro.fecha.in_([hoy.isoformat(), (hoy - dt.timedelta(days=1)).isoformat()]))
                         .order_by(Registro.fecha.desc())).scalars().all()
        r = next((x for x in regs if x.salida is None), None)
        if r is None:
            raise Conflicto("No tienes una guardia abierta para cerrar." if not regs else "Tu guardia de hoy ya está cerrada.")
        if (now - r.ping).total_seconds() > REANUDA_SEG and not alcanzable(num):
            raise Conflicto("Tu guardia se cerró por inactividad (se registró hasta tu último movimiento). Avisa a tu supervisor para que la revise.")
        from app.guardias import retos
        if any(e["estado"] == "pend" for e in retos.estados(s, r, now)):
            raise Conflicto("Tienes una verificación pendiente: respóndela (foto y ubicación) antes de terminar tu jornada.")
        r.salida, r.ping = now, now
        for p in s.execute(select(Pausa).where(Pausa.registro_id == r.id, Pausa.fin.is_(None))).scalars().all():
            p.fin, p.auto = now, True                      # comida o personal sin cerrar: se cierra con la hora de la salida y queda marcada "sin cierre"
        s.add(_evidencia("salida", r.id, foto, mime, lat, lon, prec, ip, ua, now))
        s.commit()
        return _fila(s, r, now)


def corregir(num: str, fecha: str, e: Optional[int], sal: Optional[int], quien: str, now: Optional[dt.datetime] = None) -> bool:
    """El supervisor corrige entrada y/o salida (minutos desde medianoche, hora CDMX). Se guarda aparte: lo original no se pierde."""
    now = now or ahora()
    with sesion() as s:
        r = s.execute(select(Registro).where(Registro.num == num, Registro.fecha == fecha)).scalar_one_or_none()
        if r is None:
            return False
        if e is not None:
            r.corr_e = e
        if sal is not None:
            r.corr_s = sal
        r.corr_by, r.corr_at = (quien or "")[:200], now
        f = _fila(s, r, now)
        if f["s"] is not None and f["s"] <= f["e"]:
            s.rollback()
            raise Conflicto("Con esa corrección la salida quedaría antes de la entrada.")
        s.commit()
        return True


def eliminar_registro(num: str, fecha: str) -> int:
    """Borra el registro de guardia de ese día (con su evidencia). Devuelve cuántos registros borró (0 o 1). Solo lo invoca Dirección."""
    with sesion() as s:
        ids = [r.id for r in s.execute(select(Registro).where(Registro.num == num, Registro.fecha == fecha)).scalars().all()]
        for rid in ids:
            s.query(Evidencia).filter(Evidencia.registro_id == rid).delete(synchronize_session=False)
            s.query(Pausa).filter(Pausa.registro_id == rid).delete(synchronize_session=False)
            s.query(Registro).filter(Registro.id == rid).delete(synchronize_session=False)
        s.commit()
        return len(ids)


def eliminar_de_agente(num: str) -> int:
    """Borra TODOS los registros de guardia de una persona (con su evidencia). Devuelve cuántos registros borró."""
    with sesion() as s:
        ids = [r.id for r in s.execute(select(Registro).where(Registro.num == num)).scalars().all()]
        for rid in ids:
            s.query(Evidencia).filter(Evidencia.registro_id == rid).delete(synchronize_session=False)
            s.query(Pausa).filter(Pausa.registro_id == rid).delete(synchronize_session=False)
            s.query(Registro).filter(Registro.id == rid).delete(synchronize_session=False)
        s.commit()
        return len(ids)


# ---------------------------------------------------------------- lectura
def _evs(s: Session, reg_id: int) -> Dict[str, bool]:
    rows = s.execute(select(Evidencia.tipo, Evidencia.foto_ok, Evidencia.ubic_ok).where(Evidencia.registro_id == reg_id)).all()
    return {t: (bool(f), bool(u)) for t, f, u in rows}


def dispositivo_de(ua: Optional[str]) -> Optional[str]:
    """'cel' si el navegador con el que se registró es de celular o tableta, 'pc' si es de computadora, None si no hay dato. Solo informativo para el dash."""
    u = (ua or "").lower()
    if not u:
        return None
    if any(k in u for k in ("iphone", "ipad", "ipod", "android", "mobile")):
        return "cel"
    return "pc"


def _dispositivo_entrada(s: Session, reg_id: int) -> Optional[str]:
    ua = s.execute(select(Evidencia.agente).where(Evidencia.registro_id == reg_id, Evidencia.tipo == "entrada")).scalar_one_or_none()
    return dispositivo_de(ua)


def alcanzable(num: str) -> bool:
    """Con avisos activos (push) la persona puede cerrar la pestaña: la jornada sigue abierta hasta que la termine y la verificación le llega al dispositivo."""
    try:
        from app.guardias import push
        return push.alcanzable(num)
    except Exception:                                       # noqa: BLE001  (los avisos nunca deben tumbar el registro)
        return False


def _en_pausa_larga(s: Session, r: Registro, now: dt.datetime) -> bool:
    """Con una comida o un tiempo personal en curso se tolera que la pestaña esté cerrada o el equipo dormido hasta REANUDA_SEG sin latidos."""
    if r.salida is not None or (now - r.ping).total_seconds() > REANUDA_SEG:
        return False
    return s.execute(select(Pausa.id).where(Pausa.registro_id == r.id, Pausa.fin.is_(None))).first() is not None


def _fila(s: Session, r: Registro, now: dt.datetime) -> Dict[str, Any]:
    """Registro ya interpretado: minutos de entrada/salida (con corrección si hay), si la salida es estimada y si sigue en turno."""
    ev = _evs(s, r.id)
    e = r.corr_e if r.corr_e is not None else _min(r.entrada)
    en_turno = False
    estimada = False
    if r.salida is not None:
        sal = _min(r.salida)
    elif ((now - r.ping).total_seconds() <= PING_VIVO_SEG or _en_pausa_larga(s, r, now) or alcanzable(r.num)) and r.fecha == hoy_local(now).isoformat():
        sal, en_turno = None, True
    else:
        sal, estimada = _min(r.ping) if local(r.ping).date().isoformat() == r.fecha else 23 * 60 + 59, True     # sin cierre: el último latido
    if r.corr_s is not None:
        sal, estimada, en_turno = r.corr_s, False, False
    try:
        from app.guardias import retos                      # verificación aleatoria (solo guardias de fin de semana)
        rt = retos.resumen(s, r, now)
    except Exception:                                       # noqa: BLE001  (los retos nunca deben tumbar la lectura del registro)
        rt = None
    try:
        from app.guardias import pausas                     # comida y personal (solo informativo: no cambian las horas)
        pz = pausas.resumen(s, r, now)
    except Exception:                                       # noqa: BLE001
        pz = None
    return {"num": r.num, "nombre": r.nombre, "fecha": r.fecha, "e": e, "s": sal, "estimada": estimada, "en_turno": en_turno,
            "corregida": r.corr_e is not None or r.corr_s is not None, "min": horas_min(e, sal),
            "ev_e": ev.get("entrada", (False, False)), "ev_s": ev.get("salida", (False, False)), "retos": rt, "pausas": pz,
            "disp": _dispositivo_entrada(s, r.id), "avisos": bool(alcanzable(r.num))}


def del_dia(num: str, now: Optional[dt.datetime] = None) -> Optional[Dict[str, Any]]:
    now = now or ahora()
    with sesion() as s:
        r = s.execute(select(Registro).where(Registro.num == num, Registro.fecha == hoy_local(now).isoformat())).scalar_one_or_none()
        return _fila(s, r, now) if r else None


def abierto_de_ayer(num: str, now: Optional[dt.datetime] = None) -> Optional[Dict[str, Any]]:
    now = now or ahora()
    ayer = (hoy_local(now) - dt.timedelta(days=1)).isoformat()
    with sesion() as s:
        r = s.execute(select(Registro).where(Registro.num == num, Registro.fecha == ayer, Registro.salida.is_(None))).scalar_one_or_none()
        return _fila(s, r, now) if r else None


def desde(fecha: str, now: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
    """Todos los registros con fecha >= `fecha` (AAAA-MM-DD), ya interpretados, para el dashboard."""
    now = now or ahora()
    try:
        from app.guardias import retos
        retos.barrer(now)                                   # marca (y avisa) los retos vencidos aunque el agente ya haya cerrado la pestaña
    except Exception:                                       # noqa: BLE001
        log.exception("guardias: no se pudieron revisar las verificaciones")
    with sesion() as s:
        return [_fila(s, r, now) for r in s.execute(select(Registro).where(Registro.fecha >= fecha).order_by(Registro.fecha)).scalars().all()]


# ---------------------------------------------------------------- retención de fotos y ubicaciones
RETENCION_DIAS_OMISION = 90


def retencion_dias() -> int:
    """Días que se conservan la foto y la ubicación de cada captura (guardias, Home office y verificaciones). EVIDENCIA_RETENCION_DIAS; por omisión 90
    (3 meses, acuerdo con TI del 7-nov-2026). 0 o «off» = no depurar nunca."""
    v = (os.environ.get("EVIDENCIA_RETENCION_DIAS") or "").strip().lower()
    if not v:
        return RETENCION_DIAS_OMISION
    if v in ("off", "no", "0"):
        return 0
    try:
        return max(0, int(v))
    except ValueError:
        return RETENCION_DIAS_OMISION


def depurar_evidencia(now: Optional[dt.datetime] = None, dias: Optional[int] = None, aplicar: bool = True) -> Dict[str, Any]:
    """Borra la foto y las coordenadas (lat, lon, precisión) de las capturas con más de `dias` días. Conserva la fila: la hora de la captura y las marcas
    foto_ok / ubic_ok (que sí hubo evidencia), de modo que ni las horas ni el historial de verificaciones cambian. No elimina registros ni tablas
    (solo UPDATE). Devuelve {"dias", "corte", "filas"}; con aplicar=False solo cuenta."""
    dias = retencion_dias() if dias is None else dias
    if dias <= 0:
        return {"dias": 0, "corte": None, "filas": 0}
    now = now or ahora()
    corte = now - dt.timedelta(days=dias)
    pendiente = or_(Evidencia.foto.isnot(None), Evidencia.foto_mime.isnot(None), Evidencia.lat.isnot(None), Evidencia.lon.isnot(None), Evidencia.precision_m.isnot(None))
    with sesion() as s:
        filas = s.execute(select(func.count()).select_from(Evidencia).where(Evidencia.capturado < corte, pendiente)).scalar_one()
        if aplicar and filas:
            s.execute(update(Evidencia).where(Evidencia.capturado < corte, pendiente).values(foto=None, foto_mime=None, lat=None, lon=None, precision_m=None))
            s.commit()
    if aplicar and filas:
        log.info("guardias: depuradas la foto y la ubicación de %d capturas con más de %d días (corte %s UTC)", filas, dias, corte.isoformat(timespec="seconds"))
    return {"dias": dias, "corte": corte.isoformat(timespec="seconds"), "filas": int(filas)}
