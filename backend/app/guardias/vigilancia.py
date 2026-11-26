"""
Vigilancia de las guardias de fin de semana programadas.

Guardia presencial (GP, 31-oct-2026): la persona viene a la oficina; en lugar del login se usa su primera checada del biométrico de ese día (las trae
checadas/sync.py en cache["finde"]). El aviso de «no se ha conectado» se llama «no ha checado» y solo sale si la última sincronización con el checador fue
buena (menos de 15 minutos): una falla de la API no debe acusar a nadie.

El supervisor marca la guardia (G) en Asistencia y, con ella, el horario en que esa persona debe conectarse ese día (guarda `gh` en el dataset de
asistencia; sin horario se usa el normal de la bitácora). Cuando el agente entra a su pantalla de guardia y registra su entrada, el dash la da por
cumplida (ver deriveData en dashboard.html: A en verde, R si llegó tarde, F si no se conectó). Este módulo hace la parte del servidor: avisa por correo
a los destinatarios de ASISTENCIA_NOTIFY_TO (Ramsés y Jeremy por omisión) cuando
  - se conectó tarde: su entrada fue más de GUARDIA_RETARDO_MIN (11) minutos después de la hora programada, o
  - no se ha conectado: pasaron GUARDIA_FALTA_MIN (60) minutos de la hora programada sin registro de entrada (el dash la marca como falta; el
    supervisor puede justificarla con una incidencia).
Cada aviso sale una sola vez por persona, día y tipo (se guarda en <ASISTENCIA_DATA_DIR>/guardia_avisos.json). El correo lleva persona, hora
programada y hora de conexión: nunca foto ni coordenadas. Se apaga con GUARDIA_VIGILANCIA=off. Corre en un hilo de la aplicación, una vez por minuto,
y un candado de archivo hace que solo un worker lo ejecute a la vez.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import logging
import os
import re
import tempfile
import threading
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select

from app.asistencia import store as astore
from app.checadas import store as cstore
from app.guardias import agentes, modalidad, store
from app.guardias.store import Registro, local, sesion

log = logging.getLogger("guardia.vigilancia")
_stop = threading.Event()
_thread: Optional[threading.Thread] = None
ASINCRONO = True                                           # las pruebas lo ponen en False


def activo() -> bool:
    return os.environ.get("GUARDIA_VIGILANCIA", "").strip().lower() != "off"


def _num_env(nombre: str, defecto: int) -> int:
    try:
        return max(1, int(float(os.environ.get(nombre, defecto))))
    except ValueError:
        return defecto


def retardo_min() -> int:
    return _num_env("GUARDIA_RETARDO_MIN", 11)


def falta_min() -> int:
    return _num_env("GUARDIA_FALTA_MIN", 60)


def _campana() -> str:
    return os.environ.get("GUARDIA_CAMPANA", "conekta")


# ---------------------------------------------------------------- quién tiene guardia hoy y a qué hora
def _clave_nombre(n: Any) -> Tuple[str, ...]:
    return tuple(sorted(agentes._tokens(n)))


def _num_de(nombre: str, num: str) -> str:
    """No. de Empleado de esa persona: el del dataset si lo trae; si no, el de la hoja Agentes con el mismo nombre (sin importar el orden)."""
    n = agentes.limpia_num(num)
    if n:
        return n
    k = _clave_nombre(nombre)
    for n, a in agentes.vigentes().items():
        if _clave_nombre(a["nombre"]) == k:
            return n
    return ""


def _horario_normal(nombre: str) -> Optional[int]:
    """Hora de entrada (minutos) del horario de la bitácora para esa persona; None si no se conoce."""
    try:
        path = os.environ.get("PERIOD_DATA_PATH") or "/opt/dashboard-inovitz/backend/data/period_data.json"
        from app.campanas import conekta                    # con las ediciones y bajas hechas desde Equipo encima
        data = conekta.cargar_json(path)
    except (FileNotFoundError, ValueError, OSError):
        return None
    k = _clave_nombre(nombre)
    for h in data.get("agentes_horarios") or []:
        if _clave_nombre(h.get("nombre")) == k:
            m = re.match(r"^\s*(\d{1,2}):(\d{2})", str(h.get("entrada") or ""))
            if m:
                return int(m.group(1)) * 60 + int(m.group(2))
    return None


def programadas(fecha: str) -> List[Dict[str, Any]]:
    """Guardias marcadas (G en casa, GP presencial) para esa fecha: [{nombre, num, inicio (minutos), explicito, gp}]."""
    ds = astore.load(_campana())
    out: List[Dict[str, Any]] = []
    for a in (ds or {}).get("agents", []):
        cod = (a.get("days") or {}).get(fecha)
        if cod not in ("G", "GP"):
            continue
        gh = (a.get("gh") or {}).get(fecha)
        ini = gh[0] if gh else _horario_normal(a["name"])
        num = _num_de(a["name"], a.get("num", ""))
        ofi = False
        with contextlib.suppress(Exception):
            ofi = bool(num) and modalidad.es_oficina(num, fecha)                         # dijo «oficina» y su checada lo confirmó: se vigila con el checador, no con el login
        out.append({"nombre": a["name"], "num": num, "inicio": ini, "fin": gh[1] if gh else None, "explicito": bool(gh), "gp": cod == "GP" or ofi})
    return out


def _primera_checada(num: str, fecha: str) -> Optional[int]:
    """Primera checada (minutos) de esa persona ese día en el biométrico, de lo que trajo la última sincronización; None si no hay."""
    p = (((cstore.load_cache(_campana()) or {}).get("finde") or {}).get(fecha) or {}).get("p") or {}
    v = p.get(num)
    return v[0] if v else None


def _sync_reciente(now: dt.datetime) -> bool:
    """True si la última sincronización con el checador fue buena hace menos de 15 minutos."""
    ok = (cstore.load_status(_campana()) or {}).get("ok_at")
    try:
        return bool(ok) and (now.replace(tzinfo=dt.timezone.utc) - dt.datetime.fromisoformat(ok)).total_seconds() < 900
    except ValueError:
        return False


# ---------------------------------------------------------------- avisos ya enviados (una sola vez por persona, día y tipo)
def _ruta_avisos() -> str:
    return os.path.join(astore.data_dir(), "guardia_avisos.json")


def _leer_avisos() -> Dict[str, str]:
    try:
        with open(_ruta_avisos(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _guardar_avisos(d: Dict[str, str]) -> None:
    claves = sorted(d)[-2000:]                              # no crece sin límite
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(_ruta_avisos()), prefix=".tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({k: d[k] for k in claves}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, _ruta_avisos())
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


# ---------------------------------------------------------------- correo
def _hhmm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def _texto_gp(tipo: str, nombre: str, num: str, fecha: str, inicio: int, entrada: Optional[int]) -> Dict[str, str]:
    base = f"{nombre} (No. de Empleado {num or 's/n'})"
    if tipo == "tarde":
        asunto = f"Guardia presencial: {nombre} checó tarde su guardia del {fecha}"
        cuerpo = (f"{base} checó en el biométrico a las {_hhmm(entrada)} (hora CDMX) en su guardia presencial del {fecha}; estaba programada a las {_hhmm(inicio)}, "
                  f"{entrada - inicio} minutos antes (la tolerancia es de {retardo_min()} minutos). En Asistencia queda como retardo.")
    else:
        asunto = f"Guardia presencial: {nombre} no ha checado en su guardia del {fecha}"
        cuerpo = (f"{base} no tiene checada en el biométrico en su guardia presencial del {fecha}, programada a las {_hhmm(inicio)} (hora CDMX); ya pasaron {falta_min()} minutos. "
                  f"En Asistencia queda como falta injustificada por revisar; el supervisor puede justificarla desde la celda si hubo un motivo.")
    return {"subject": asunto, "text": cuerpo + "\n\nMensaje automático del Dashboard Inovitz."}


def _texto(tipo: str, nombre: str, num: str, fecha: str, inicio: int, entrada: Optional[int], gp: bool = False) -> Dict[str, str]:
    if gp:
        return _texto_gp(tipo, nombre, num, fecha, inicio, entrada)
    base = f"{nombre} (No. de Empleado {num or 's/n'})"
    if tipo == "tarde":
        asunto = f"Guardia: {nombre} se conectó tarde a su guardia del {fecha}"
        cuerpo = (f"{base} registró su entrada de la guardia del {fecha} a las {_hhmm(entrada)} (hora CDMX); su guardia estaba programada a las {_hhmm(inicio)}, "
                  f"{entrada - inicio} minutos antes (la tolerancia es de {retardo_min()} minutos). En Asistencia queda como retardo.")
    else:
        asunto = f"Guardia: {nombre} no se ha conectado a su guardia del {fecha}"
        cuerpo = (f"{base} no ha registrado su entrada de la guardia del {fecha}, programada a las {_hhmm(inicio)} (hora CDMX); ya pasaron {falta_min()} minutos. "
                  f"En Asistencia queda como falta injustificada por revisar; el supervisor puede justificarla desde la celda si hubo un motivo.")
    return {"subject": asunto, "text": cuerpo + "\n\nMensaje automático del Dashboard Inovitz."}


def _envia(tipo: str, nombre: str, num: str, fecha: str, inicio: int, entrada: Optional[int], gp: bool = False) -> None:
    def _hilo() -> None:
        try:
            from app.notify import mailer
            m = _texto(tipo, nombre, num, fecha, inicio, entrada, gp)
            ok, detalle = mailer.send(mailer.notify_recipients(), m["subject"], m["text"])
            log.info("guardia %s %s (%s): correo %s (%s)", num, fecha, tipo, "enviado" if ok else "NO enviado", detalle)
        except Exception:                                  # noqa: BLE001  (un correo que falla no debe tumbar nada)
            log.exception("guardia %s %s: no se pudo avisar", num, fecha)
    if ASINCRONO:
        threading.Thread(target=_hilo, daemon=True).start()
    else:
        _hilo()


# ---------------------------------------------------------------- avisos push (verificaciones y recordatorios)
def _push_retos(now: dt.datetime) -> None:
    """Avisa al dispositivo de quien tiene una verificación pendiente (aunque tenga la pestaña cerrada) y marca las que vencieron sin respuesta."""
    from app.guardias import push, retos
    if not push.configurado():
        return
    retos.barrer(now)
    with sesion() as s:
        regs = s.execute(select(Registro).where(Registro.salida.is_(None), Registro.fecha.in_(retos._fechas(now)))).scalars().all()
        for r in regs:
            if not push.alcanzable(r.num):
                continue
            evs = retos._evs(s, r.id)
            for e in retos.estados(s, r, now):
                if e["estado"] != "pend":
                    continue
                fin = e["due"] + retos.ventana()
                vence = local(fin).strftime("%H:%M")
                home = True                                          # la jornada se registra en Auxiliares, también en fin de semana
                if f"push{e['k']}" not in evs:
                    if push.enviar(r.num, **_kw(push.aviso_reto(vence, home=home)), url=push.url_de(r.fecha), ttl_seg=int(retos.ventana().total_seconds())):
                        s.add(store._evidencia(f"push{e['k']}", r.id, None, None, None, None, None, None, "push", now))
                        s.commit()
                elif (fin - now).total_seconds() <= 300:       # quedan 5 minutos: un recordatorio
                    if push.una_vez(f"{r.num}|{r.fecha}|reto{e['k']}b", now):
                        push.enviar(r.num, **_kw(push.aviso_reto(vence, True, home=home)), url=push.url_de(r.fecha), ttl_seg=300)


def _push_limites(now: dt.datetime) -> None:
    """Parche 18.25: a quien está en Comida o Personal y ya casi se le acaba el tiempo, un aviso suave a su dispositivo (una sola vez por tramo)."""
    from app.auxiliares import limites
    from app.guardias import push
    if not push.configurado():
        return
    for x in limites.por_terminar(now):
        if push.alcanzable(x["num"]):
            push.avisar(x["num"], f"{x['clave']}|lim", push.aviso_limite(x["estado"], int(round(x["resta"]))), now, ttl_seg=300)


def _kw(a: Dict[str, Any]) -> Dict[str, Any]:
    return {"titulo": a["titulo"], "cuerpo": a["cuerpo"], "tag": a.get("tag", "guardia"), "requiere": bool(a.get("requiere"))}


def _push_recordatorios(now: dt.datetime, fecha: str, ahora_min: int, prog: List[Dict[str, Any]]) -> None:
    """Guardia en casa (G): recordar el registro de la entrada y terminar la jornada. Solo a quien tiene avisos activos; cada uno una sola vez."""
    from app.guardias import push
    if not push.configurado():
        return
    with sesion() as s:
        for g in prog:
            if g.get("gp") or not g["num"] or g["inicio"] is None or not push.alcanzable(g["num"]):
                continue
            r = s.execute(select(Registro).where(Registro.num == g["num"], Registro.fecha == fecha)).scalar_one_or_none()
            ini, fin = g["inicio"], g.get("fin")
            if r is None:                                   # aún no registra su entrada
                if ini <= ahora_min < ini + falta_min():
                    push.avisar(g["num"], f"{g['num']}|{fecha}|rec_entrada", push.aviso_entrada(_hhmm(ini)), now)
                    if ahora_min >= ini + max(1, retardo_min() - 3):
                        push.avisar(g["num"], f"{g['num']}|{fecha}|rec_entrada2", push.aviso_entrada(_hhmm(ini), True), now)
            elif r.salida is None and fin is not None and fin <= ahora_min < fin + 180:      # guardia abierta pasada su hora de salida
                push.avisar(g["num"], f"{g['num']}|{fecha}|rec_salida", push.aviso_salida(_hhmm(fin)), now)
                if ahora_min >= fin + 20:
                    push.avisar(g["num"], f"{g['num']}|{fecha}|rec_salida2", push.aviso_salida(_hhmm(fin), True), now)


# ---------------------------------------------------------------- revisión
def revisar(now: Optional[dt.datetime] = None) -> int:
    """Revisa las guardias programadas de hoy y envía los avisos que correspondan. Devuelve cuántos envió."""
    if not activo():
        return 0
    now = now or store.ahora()
    ahora_l = local(now)
    fecha = ahora_l.date().isoformat()
    ahora_min = ahora_l.hour * 60 + ahora_l.minute
    try:
        _push_retos(now)                                    # avisos push de las verificaciones (y las que vencieron sin respuesta)
    except Exception:                                       # noqa: BLE001
        log.exception("avisos push de verificaciones: error")
    try:
        _push_limites(now)                                  # Comida / Personal por terminar (aviso suave al agente)
    except Exception:                                       # noqa: BLE001
        log.exception("avisos de límite de Auxiliares: error")
    enviados = 0
    pendientes: List[Tuple[str, str, str, int, Optional[int], bool]] = []
    prog = programadas(fecha)
    if not prog:
        return 0
    try:
        _push_recordatorios(now, fecha, ahora_min, prog)    # recordatorios de la guardia en casa: entrada y salida
    except Exception:                                       # noqa: BLE001
        log.exception("recordatorios push de guardia: error")
    with astore._lock("guardia_avisos"):
        avisos = _leer_avisos()
        with sesion() as s:
            for g in prog:
                if g["inicio"] is None or not g["num"]:
                    continue                                # sin horario o sin No. de Empleado no se puede evaluar
                tipo, ent = None, None
                if g.get("gp"):                             # presencial: manda el checador, no el login
                    ent = _primera_checada(g["num"], fecha)
                    if ent is not None:
                        if ent - g["inicio"] > retardo_min():
                            tipo = "tarde"
                    elif ahora_min >= g["inicio"] + falta_min() and _sync_reciente(now):
                        tipo = "falta"
                    if tipo is None:
                        continue
                    clave = f"{g['num']}|{fecha}|{tipo}"
                    if clave in avisos:
                        continue
                    avisos[clave] = now.isoformat(timespec="seconds")
                    pendientes.append((tipo, g["nombre"], g["num"], g["inicio"], ent, True))
                    continue
                r = s.execute(select(Registro).where(Registro.num == g["num"], Registro.fecha == fecha)).scalar_one_or_none()
                if r is not None:
                    ent = r.corr_e if r.corr_e is not None else store._min(r.entrada)
                    if ent - g["inicio"] > retardo_min():
                        tipo = "tarde"
                elif ahora_min >= g["inicio"] + falta_min():
                    tipo = "falta"
                if tipo is None:
                    continue
                clave = f"{g['num']}|{fecha}|{tipo}"
                if clave in avisos:
                    continue
                avisos[clave] = now.isoformat(timespec="seconds")
                pendientes.append((tipo, g["nombre"], g["num"], g["inicio"], ent, False))
        if pendientes:
            _guardar_avisos(avisos)
    for tipo, nombre, num, inicio, ent, gp in pendientes:
        _envia(tipo, nombre, num, fecha, inicio, ent, gp)
        enviados += 1
    return enviados


# ---------------------------------------------------------------- hilo de fondo
def _leader() -> Optional[Any]:
    f = open(os.path.join(astore.data_dir(), ".guardia_vigilancia.lock"), "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


_DEPURADO: Dict[str, str] = {}


def depura_si_toca(now: Optional[dt.datetime] = None) -> Optional[int]:
    """Una vez al día, después de las 03:00 hora de CDMX (el respaldo corre a las 02:30), borra la foto y la ubicación de lo que ya cumplió el plazo de
    retención (EVIDENCIA_RETENCION_DIAS, 90 por omisión). Devuelve cuántas capturas depuró, o None si hoy no tocaba."""
    now = now or store.ahora()
    loc = local(now)
    hoy = loc.date().isoformat()
    if loc.hour < 3 or _DEPURADO.get("fecha") == hoy or store.retencion_dias() <= 0:
        return None
    _DEPURADO["fecha"] = hoy
    return store.depurar_evidencia(now)["filas"]


def _loop() -> None:
    log.info("vigilancia de guardias activa (cada 60 s)")
    while not _stop.is_set():
        lk = _leader()
        if lk:
            try:
                if activo():
                    revisar()
            except Exception:                              # noqa: BLE001
                log.exception("vigilancia de guardias: error inesperado")
            try:
                depura_si_toca()
            except Exception:                              # noqa: BLE001
                _DEPURADO.pop("fecha", None)               # se reintenta en el siguiente minuto
                log.exception("retención de evidencia: no se pudo depurar")
            finally:
                lk.close()
        _stop.wait(60)


def start_background() -> bool:
    global _thread
    if (not activo() and store.retencion_dias() <= 0) or os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="guardia-vigilancia", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()
