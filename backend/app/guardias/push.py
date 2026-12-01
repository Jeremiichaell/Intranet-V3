"""
Avisos push (Web Push) para el agente en guardia: iPhone, Android y PC, con la pestaña cerrada o el celular bloqueado.

Qué avisa (3-nov-2026, pedido de Jeremy):
  - Verificación de presencia (los 2 retos de foto y ubicación): al llegar la hora y un recordatorio si faltan pocos minutos.
  - Recordatorios de la guardia en casa (G): registrar la entrada (a la hora y poco antes de que cuente como retardo) y terminar la jornada.
El aviso es genérico (sin nombre, ubicación ni foto) y al tocarlo abre /guardia, que ya abre sola la pantalla de la verificación pendiente.

Cómo funciona: el navegador del agente se suscribe (service worker + clave pública VAPID) y manda su suscripción a POST /api/guardia/push/suscribir;
aquí se guarda en la tabla guardia_push. El servidor firma cada envío con la clave privada VAPID (librería pywebpush) y lo entrega el servicio push del
navegador (Google, Apple, Microsoft o Mozilla). Sin las variables, sin pywebpush o sin la tabla, los avisos quedan apagados y TODO lo demás sigue igual.

Variables: GUARDIA_PUSH_PUBLICA y GUARDIA_PUSH_PRIVADA (se generan con `python -m app.guardias.push generar`), GUARDIA_PUSH_CONTACTO
(mailto:… o https://… que identifica al servidor ante los servicios push; obligatorio para Apple) y GUARDIA_PUSH=off para apagarlo.

La tabla guardia_push se crea sola, aparte del resto de las tablas: si el usuario de la base no puede crearla, solo se apagan los avisos.
No se guarda ningún dato personal además del No. de Empleado y los datos técnicos de la suscripción (se borran al dar de baja la cuenta o si el
servicio push la rechaza).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import os
import tempfile
import threading
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import Column, DateTime, Integer, String, delete, select
from sqlalchemy.orm import DeclarativeBase

from app.asistencia import store as astore
from app.guardias import store
from app.guardias.store import sesion

log = logging.getLogger("guardia.push")
ASINCRONO = True                                           # las pruebas lo ponen en False
MAX_SUB_POR_AGENTE = 5                                     # celular, PC, tableta… más de 5 y se descartan las más viejas
MAX_FALLOS = 5                                             # fallos seguidos que no son un rechazo definitivo (404/410) antes de descartar la suscripción


class BasePush(DeclarativeBase):                           # aparte de store.Base: su tabla se crea sola y, si no se puede, solo se apagan los avisos
    pass


class Suscripcion(BasePush):
    __tablename__ = "guardia_push"
    id = Column(Integer, primary_key=True, autoincrement=True)
    num = Column(String(40), nullable=False, index=True)             # No. de Empleado
    endpoint = Column(String(700), nullable=False, unique=True)
    p256dh = Column(String(200), nullable=False)
    auth = Column(String(100), nullable=False)
    agente = Column(String(300), nullable=True)                      # user-agent (para distinguir celular de PC)
    creado = Column(DateTime, nullable=False)                        # UTC
    ultimo_ok = Column(DateTime, nullable=True)                      # último envío aceptado por el servicio push
    fallos = Column(Integer, nullable=False, default=0)


_lock = threading.Lock()
_tablas_ok: Dict[str, bool] = {}


# ---------------------------------------------------------------- configuración
def _env(n: str) -> str:
    return (os.environ.get(n) or "").strip()


def _libreria():
    try:
        import pywebpush                                    # noqa: WPS433
        return pywebpush
    except Exception:                                       # noqa: BLE001
        return None


def configurado() -> bool:
    """Hay claves, contacto y librería (aún no se sabe si la tabla se puede usar)."""
    if _env("GUARDIA_PUSH").lower() == "off":
        return False
    return bool(_env("GUARDIA_PUSH_PUBLICA") and _env("GUARDIA_PUSH_PRIVADA") and _env("GUARDIA_PUSH_CONTACTO") and _libreria())


def clave_publica() -> str:
    return _env("GUARDIA_PUSH_PUBLICA")


def clave_valida() -> bool:
    """La clave pública VAPID es un punto P-256 sin comprimir: 65 bytes que empiezan en 0x04 (87 caracteres en base64 URL). Si viene mal escrita en el .env
    (comillas, espacios, un carácter de menos o una clave privada), el navegador rechaza la suscripción con «applicationServerKey is not valid»."""
    import base64
    import re
    k = clave_publica()
    if not re.fullmatch(r"[A-Za-z0-9_-]{86,87}={0,2}", k):         # base64 URL sin relleno y sin comillas ni espacios
        return False
    try:
        raw = base64.urlsafe_b64decode(k + "=" * ((4 - len(k) % 4) % 4))
    except Exception:                                       # noqa: BLE001
        return False
    return len(raw) == 65 and raw[0] == 4


def _tabla_lista(s) -> bool:
    """Crea la tabla la primera vez; si no se puede (permisos), devuelve False y los avisos quedan apagados."""
    eng = s.get_bind()
    k = str(eng.url)
    with _lock:
        if k in _tablas_ok:
            return _tablas_ok[k]
        try:
            Suscripcion.__table__.create(eng, checkfirst=True)
            _tablas_ok[k] = True
        except Exception:                                   # noqa: BLE001
            log.exception("avisos push: no se pudo crear/usar la tabla guardia_push; los avisos quedan apagados (ver LEEME para el DDL)")
            _tablas_ok[k] = False
        return _tablas_ok[k]


def activo() -> bool:
    if not configurado():
        return False
    try:
        with sesion() as s:
            return _tabla_lista(s)
    except Exception:                                       # noqa: BLE001
        return False


def reset() -> None:                                        # solo pruebas
    with _lock:
        _tablas_ok.clear()
    _cache.clear()


# ---------------------------------------------------------------- suscripciones
# Solo se aceptan direcciones de los servicios push de los navegadores: el servidor hace POST a esa dirección, y si un agente
# pudiera registrar una dirección interna (SSRF) el servidor la llamaría. Se compara el nombre de host completo, no el texto.
_HOSTS_PUSH_EXACTOS = ("fcm.googleapis.com",)
_HOSTS_PUSH_SUFIJOS = (".push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")


def _host_push_ok(ep: str) -> bool:
    from urllib.parse import urlsplit
    try:
        u = urlsplit(ep)
        host = (u.hostname or "").lower().rstrip(".")
        puerto = u.port
    except ValueError:
        return False
    if u.scheme != "https" or u.username or u.password or puerto not in (None, 443) or not host:
        return False
    return host in _HOSTS_PUSH_EXACTOS or any(host.endswith(suf) for suf in _HOSTS_PUSH_SUFIJOS)


def _valida(sub: Dict[str, Any]) -> Tuple[str, str, str]:
    ep = str((sub or {}).get("endpoint") or "")
    k = (sub or {}).get("keys") or {}
    p, a = str(k.get("p256dh") or ""), str(k.get("auth") or "")
    if not ep.startswith("https://") or len(ep) > 700 or not p or not a or len(p) > 200 or len(a) > 100 or not _host_push_ok(ep):
        raise ValueError("Suscripción no válida.")
    return ep, p, a


def suscribir(num: str, sub: Dict[str, Any], ua: str = "", now: Optional[dt.datetime] = None) -> int:
    """Guarda (o reasigna a esta persona) la suscripción de este dispositivo. Devuelve cuántos dispositivos tiene la persona."""
    ep, p, a = _valida(sub)
    now = now or store.ahora()
    with sesion() as s:
        if not _tabla_lista(s):
            raise RuntimeError("Los avisos no están disponibles en el servidor.")
        fila = s.execute(select(Suscripcion).where(Suscripcion.endpoint == ep)).scalar_one_or_none()
        if fila is None:
            s.add(Suscripcion(num=num, endpoint=ep, p256dh=p, auth=a, agente=(ua or "")[:300], creado=now, fallos=0))
        else:                                               # el mismo dispositivo con otra cuenta (se prestó el celular) o claves nuevas
            fila.num, fila.p256dh, fila.auth, fila.agente, fila.fallos = num, p, a, (ua or "")[:300], 0
        s.flush()
        todas = s.execute(select(Suscripcion).where(Suscripcion.num == num).order_by(Suscripcion.id.desc())).scalars().all()
        for vieja in todas[MAX_SUB_POR_AGENTE:]:
            s.delete(vieja)
        s.commit()
        _olvida(num)
        return min(len(todas), MAX_SUB_POR_AGENTE)


def baja(num: str, endpoint: str) -> int:
    with sesion() as s:
        if not _tabla_lista(s):
            return 0
        r = s.execute(delete(Suscripcion).where(Suscripcion.num == num, Suscripcion.endpoint == endpoint))
        s.commit()
        _olvida(num)
        return r.rowcount or 0


def baja_de_agente(num: str) -> int:
    """Al dar de baja o eliminar la cuenta: se borran sus dispositivos."""
    try:
        with sesion() as s:
            if not _tabla_lista(s):
                return 0
            r = s.execute(delete(Suscripcion).where(Suscripcion.num == num))
            s.commit()
            _olvida(num)
            return r.rowcount or 0
    except Exception:                                       # noqa: BLE001
        return 0


def cuantas(num: str) -> int:
    if not configurado():
        return 0
    try:
        with sesion() as s:
            if not _tabla_lista(s):
                return 0
            return len(s.execute(select(Suscripcion.id).where(Suscripcion.num == num)).all())
    except Exception:                                       # noqa: BLE001
        return 0


_cache: Dict[str, Tuple[float, bool]] = {}


def _olvida(num: str) -> None:
    _cache.pop(num, None)


def alcanzable(num: str) -> bool:
    """La persona tiene al menos un dispositivo con avisos: la verificación y los recordatorios le llegan aunque cierre la pestaña.
    Se recuerda 20 s para no consultar la base en cada fila de cada lista."""
    import time
    t = time.monotonic()
    v = _cache.get(num)
    if v and t - v[0] < 20:
        return v[1]
    r = cuantas(num) > 0
    _cache[num] = (t, r)
    return r


# ---------------------------------------------------------------- envío
def _enviar_uno(sub: Dict[str, Any], carga: str, ttl: int, urgente: bool) -> Tuple[bool, Optional[int]]:
    """Una entrega al servicio push. (ok, código HTTP si lo rechazó). Se separa para poder simularla en las pruebas."""
    lib = _libreria()
    try:
        lib.webpush(subscription_info=sub, data=carga, vapid_private_key=_env("GUARDIA_PUSH_PRIVADA"),
                    vapid_claims={"sub": _env("GUARDIA_PUSH_CONTACTO")}, ttl=ttl, headers={"Urgency": "high" if urgente else "normal"}, timeout=10)
        return True, None
    except Exception as e:                                  # noqa: BLE001
        resp = getattr(e, "response", None)
        code = getattr(resp, "status_code", None)
        log.info("push: el servicio rechazó el envío (%s): %s", code, str(e)[:160])
        return False, code


def enviar(num: str, titulo: str, cuerpo: str, url: str = "/guardia", tag: str = "guardia", ttl_seg: int = 900, urgente: bool = True,
           requiere: bool = False) -> int:
    """Manda el aviso a todos los dispositivos de la persona. Devuelve cuántos lo aceptaron. Nunca lanza."""
    if not configurado():
        return 0
    try:
        with sesion() as s:
            if not _tabla_lista(s):
                return 0
            subs = s.execute(select(Suscripcion).where(Suscripcion.num == num)).scalars().all()
            lista = [(x.id, {"endpoint": x.endpoint, "keys": {"p256dh": x.p256dh, "auth": x.auth}}) for x in subs]
        if not lista:
            return 0
        carga = json.dumps({"t": titulo, "b": cuerpo, "u": url, "tag": tag, "req": bool(requiere)}, ensure_ascii=False)
        ok_n, borrar, fallo, now = 0, [], [], store.ahora()
        for sid, sub in lista:
            ok, code = _enviar_uno(sub, carga, ttl_seg, urgente)
            if ok:
                ok_n += 1
            elif code in (404, 410):                        # el navegador ya no existe o revocó el permiso
                borrar.append(sid)
            else:
                fallo.append(sid)
        with sesion() as s:
            for x in s.execute(select(Suscripcion).where(Suscripcion.id.in_([i for i, _ in lista]))).scalars().all():
                if x.id in borrar:
                    s.delete(x)
                elif x.id in fallo:
                    x.fallos = (x.fallos or 0) + 1
                    if x.fallos >= MAX_FALLOS:
                        s.delete(x)
                else:
                    x.ultimo_ok, x.fallos = now, 0
            s.commit()
        if borrar:
            _olvida(num)
        return ok_n
    except Exception:                                       # noqa: BLE001  (un aviso que falla nunca debe tumbar nada)
        log.exception("push: no se pudo enviar a %s", num)
        return 0


def enviar_async(*a: Any, **k: Any) -> None:
    if ASINCRONO:
        threading.Thread(target=lambda: enviar(*a, **k), daemon=True).start()
    else:
        enviar(*a, **k)


# ---------------------------------------------------------------- avisos ya enviados (uno solo por persona, día y tipo)
def _ruta() -> str:
    return os.path.join(astore.data_dir(), "guardia_push_avisos.json")


def _leer() -> Dict[str, str]:
    try:
        with open(_ruta(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _guardar(d: Dict[str, str]) -> None:
    claves = sorted(d)[-3000:]
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(_ruta()), prefix=".tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({k: d[k] for k in claves}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, _ruta())
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def una_vez(clave: str, now: Optional[dt.datetime] = None) -> bool:
    """True la primera vez que se pide esa clave (y la anota); False si ya se envió."""
    now = now or store.ahora()
    with astore._lock("guardia_push_avisos"):
        d = _leer()
        if clave in d:
            return False
        d[clave] = now.isoformat(timespec="seconds")
        _guardar(d)
        return True


# ---------------------------------------------------------------- textos (genéricos: sin nombre, foto ni ubicación)
def url_de(fecha_iso: str) -> str:
    """Pantalla que abre el aviso: la jornada (Home office, entre semana y en fin de semana) vive en /auxiliares."""
    return "/auxiliares"


def aviso_reto(vence_hhmm: str, recordatorio: bool = False, home: bool = False) -> Dict[str, Any]:
    que = "tu jornada" if home else "tu guardia"
    if recordatorio:
        return {"titulo": "Verificación pendiente", "cuerpo": f"Te quedan pocos minutos: responde antes de las {vence_hhmm}.", "tag": "reto", "requiere": True}
    return {"titulo": "Verificación de presencia", "cuerpo": f"Confirma que sigues en {que} con una foto y tu ubicación antes de las {vence_hhmm}.", "tag": "reto", "requiere": True}


def aviso_entrada(hhmm: str, ultimo: bool = False) -> Dict[str, Any]:
    if ultimo:
        return {"titulo": "Registra tu entrada", "cuerpo": "Aún no inicias tu jornada. Después de unos minutos cuenta como retardo.", "tag": "entrada", "requiere": False}
    return {"titulo": "Tu jornada empieza", "cuerpo": f"Tu jornada es a las {hhmm}. Inicia en Auxiliares con foto y ubicación (Home office) o con tu checada (Site).", "tag": "entrada", "requiere": False}


def aviso_salida(hhmm: str, insiste: bool = False) -> Dict[str, Any]:
    if insiste:
        return {"titulo": "Termina tu jornada", "cuerpo": "Sigues con la jornada abierta. Toca «Finalizar jornada» con foto y ubicación para que cuenten tus horas.", "tag": "salida", "requiere": False}
    return {"titulo": "Tu jornada terminó", "cuerpo": f"Tu jornada terminaba a las {hhmm}. Toca «Finalizar jornada» con foto y ubicación.", "tag": "salida", "requiere": False}


def aviso_limite(estado: str, minutos: int) -> Dict[str, Any]:
    """Aviso suave al agente: su Comida o su Personal está por terminar (una sola vez por tramo, sin nombre ni datos)."""
    que = "tu tiempo de comida" if estado == "com" else ("tu tiempo de desayuno" if estado == "des" else "tu tiempo personal")
    cuando = "queda poco" if minutos <= 1 else f"quedan {minutos} min"
    return {"titulo": "Tu tiempo está por terminar", "cuerpo": f"De {que} {cuando}. Cuando regreses, toca «En línea».", "tag": "limite", "requiere": False}


def avisar(num: str, clave: str, a: Dict[str, Any], now: Optional[dt.datetime] = None, ttl_seg: int = 900) -> bool:
    """Envía un aviso una sola vez (por clave) si la persona tiene dispositivos con avisos. Devuelve si lo envió."""
    if not configurado() or not alcanzable(num):
        return False
    if not una_vez(clave, now):
        return False
    enviar_async(num, a["titulo"], a["cuerpo"], "/auxiliares", a.get("tag", "guardia"), ttl_seg, True, bool(a.get("requiere")))
    return True


def probar(num: str) -> int:
    hoy = dt.datetime.now(store.TZ).date().isoformat()
    u = url_de(hoy)
    return enviar(num, "Aviso de prueba", "Así te avisaremos de la verificación de presencia. Tócalo para abrir tu pantalla" + (" de jornada." if u == "/auxiliares" else " de guardia."), u, "prueba", 300, True, False)


# ---------------------------------------------------------------- claves VAPID
def generar_claves() -> Dict[str, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    import base64
    k = ec.generate_private_key(ec.SECP256R1())
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()          # noqa: E731
    priv = b64(k.private_numbers().private_value.to_bytes(32, "big"))
    pub = b64(k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    return {"GUARDIA_PUSH_PUBLICA": pub, "GUARDIA_PUSH_PRIVADA": priv}


if __name__ == "__main__":                                  # python -m app.guardias.push generar
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "generar":
        for k, v in generar_claves().items():
            print(f"{k}={v}")
        print("GUARDIA_PUSH_CONTACTO=mailto:<correo de TI que identifica al servidor>   # obligatorio; ej. el buzón que ya manda los avisos")
    else:
        print("Uso: python -m app.guardias.push generar")
