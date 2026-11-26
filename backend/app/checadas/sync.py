"""
Sincronización con la API de asistencia: un ciclo (run_cycle) y el hilo de fondo que lo repite.

Qué trae y para qué:
  - GET /asistencia (cálculo OFICIAL de RH: incidencias; las horas extra las tiene apagadas RH desde el 1-oct-2026, ver mapping.extra_efectiva): ventana de los últimos
    LOOKBACK días en cada refresco; la primera vez, BACKFILL días. Se pide con solo_incidencias=false.
  - GET /checadas del día de hoy, de forma incremental (despues_de = último id): /asistencia no evalúa el día en
    curso, así que estas checadas sirven para mostrar "en turno desde HH:MM".
Solo se guardan personas cuyo No. de Empleado está en la hoja Agentes de la bitácora (el token ve solo la empresa INOVITZ y no se puede limitar por área o campaña).

Seguridad / buen trato a la API:
  - Solo en el horario del servicio de asistencia (lunes a viernes 08:00–22:00, hora de CDMX); fuera de él no se llama. Excepción (31-oct-2026): si hay
    guardia presencial (GP) marcada para un sábado o domingo, ese día también se consulta (por omisión de 07:00 a 23:00, ASISTENCIA_API_FINDE_HORAS="7-23";
    ASISTENCIA_API_FINDE=0 lo apaga) y solo para traer las checadas de ESOS días: ver «guardia presencial» abajo.
  - Guardia presencial (GP): el supervisor marca GP a quien viene en persona a su guardia de fin de semana; su asistencia sale del checador y no del login.
    Las checadas crudas de cada día GP se guardan en cache["finde"][AAAA-MM-DD] = {last_id, p: {num: [minutos]}, cerrado}; un día pasado se consulta
    una última vez (cerrado) y ya no se vuelve a llamar. El router las convierte en el registro de guardia del día (primera y última checada).
  - 401/403: se detiene TODO y se espera con tiempos crecientes (1 h, 2 h, 4 h … tope 12 h) para no provocar el
    bloqueo de IP; el mensaje al usuario nunca incluye el token.
  - Con varios workers de uvicorn solo uno sincroniza a la vez (candado de archivo no bloqueante).

Variables de entorno (todas opcionales salvo el token):
  ASISTENCIA_API_TOKEN, ASISTENCIA_API_URL, ASISTENCIA_API_EMPRESA (filtro opcional para reducir volumen),
  ASISTENCIA_API_SYNC_SECONDS (120), ASISTENCIA_API_ASIST_SECONDS (600), ASISTENCIA_API_LOOKBACK_DIAS (14),
  ASISTENCIA_API_BACKFILL_DIAS (60), ASISTENCIA_API_RESPETAR_HORARIO (1; 0 = llamar a cualquier hora),
  ASISTENCIA_API_SYNC (0 = no arrancar el hilo aunque haya token).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import logging
import os
import threading
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from app.checadas import client as api
from app.asistencia import store as astore
from app.checadas import mapping, store

log = logging.getLogger("checadas")
TZ = ZoneInfo("America/Mexico_City")
HORA_INI, HORA_FIN = 8, 22            # servicio de asistencia: L–V 08:00–22:00


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def campanas() -> list:
    """Las de ASISTENCIA_CAMPANAS más las dadas de alta desde el dashboard («Nueva campaña»): su gente sale del layout (mapping.nums_de)."""
    base = [c.strip() for c in os.environ.get("ASISTENCIA_CAMPANAS", "conekta").split(",") if c.strip()]
    try:
        from app.campanas import store as cstore
        base += [s for s in sorted(cstore.definidas()) if s not in base]
        if cstore.activo() and "lider" not in base:          # «Liderazgo y administración»: sus checadas se sincronizan como las de una campaña
            base.append("lider")
    except Exception:                                         # noqa: BLE001
        pass
    return base


class Compartido:
    """Envuelve al cliente de la API para que las campañas de una misma pasada no repitan la misma consulta: el token ve a toda la empresa,
    así que lo que se pide es idéntico para todas y cada una solo filtra por sus números."""
    def __init__(self, cli: api.Client):
        self._cli, self._m = cli, {}

    @property
    def calls(self) -> int:
        return self._cli.calls

    def asistencia(self, desde, hasta, empresa=None):
        k = ("a", desde, hasta, empresa)
        if k not in self._m:
            self._m[k] = self._cli.asistencia(desde, hasta, empresa)
        return self._m[k]

    def checadas(self, dia, despues_de=0, empresa=None):
        k = ("c", dia, despues_de, empresa)
        if k not in self._m:
            self._m[k] = list(self._cli.checadas(dia, despues_de, empresa))
        return iter(self._m[k])


def finde_activo() -> bool:
    return os.environ.get("ASISTENCIA_API_FINDE", "1").strip().lower() not in ("0", "off", "no")


def finde_siempre() -> bool:
    """Todos los sábados y domingos se consultan las checadas (no solo los que tienen guardia presencial marcada). ASISTENCIA_API_FINDE_SIEMPRE=0 lo apaga."""
    return finde_activo() and os.environ.get("ASISTENCIA_API_FINDE_SIEMPRE", "1").strip().lower() not in ("0", "off", "no")


def _finde_horas() -> tuple:
    try:
        a, b = os.environ.get("ASISTENCIA_API_FINDE_HORAS", "7-23").split("-", 1)
        return int(a), int(b)
    except ValueError:
        return 7, 23


def en_horario(now: dt.datetime, finde: bool = False) -> bool:
    """Lunes a viernes 08–22. Sábado y domingo solo si `finde` (hay guardia presencial ese día) y no está apagado."""
    n = now.astimezone(TZ)
    if n.weekday() < 5:
        return HORA_INI <= n.hour < HORA_FIN
    if finde and finde_activo():
        a, b = _finde_horas()
        return a <= n.hour < b
    return False


def gp_fechas(camp: str, hoy: dt.date) -> set:
    """Fechas (AAAA-MM-DD) de sábado/domingo, de los últimos 14 días hasta hoy, en las que el supervisor marcó guardia presencial (GP) a alguien."""
    try:
        ds = astore.load(camp)
    except Exception:                                         # noqa: BLE001
        return set()
    desde = (hoy - dt.timedelta(days=14)).isoformat()
    out = set()
    for a in (ds or {}).get("agents", []):
        for d, c in (a.get("days") or {}).items():
            if c == "GP" and desde <= d <= hoy.isoformat():
                out.add(d)
    return out


def _iso(now: dt.datetime) -> str:
    return now.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def _set(camp: str, st: Dict[str, Any], estado: str, mensaje: str, now: dt.datetime, ok: bool = False) -> Dict[str, Any]:
    st.update({"estado": estado, "mensaje": mensaje, "try_at": _iso(now)})
    if ok:
        st["ok_at"] = _iso(now)
    store.save_status(camp, st)
    return st


def run_cycle(camp: str, now: Optional[dt.datetime] = None, cli: Optional[api.Client] = None, force: bool = False) -> Dict[str, Any]:
    """Un ciclo de sincronización. Devuelve el estado resultante (el mismo que se guarda en {camp}.status.json)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    st = store.load_status(camp)

    hoy_l = now.astimezone(TZ).date()
    gp = gp_fechas(camp, hoy_l)
    if finde_siempre():                                       # sábado y domingo la asistencia sale del checador (Site) o de Auxiliares (Home): se traen las checadas de hoy y, ya cerrado, las de ayer
        for k in (0, 1):
            d = hoy_l - dt.timedelta(days=k)
            if d.weekday() >= 5:
                gp.add(d.isoformat())
    with contextlib.suppress(Exception):                      # agentes que dijeron «oficina» y esperan que aparezca su checada: se trae ese día aunque no haya GP
        from app.guardias import modalidad
        gp |= modalidad.fechas_pendientes((hoy_l - dt.timedelta(days=1)).isoformat())
    if not force and os.environ.get("ASISTENCIA_API_RESPETAR_HORARIO", "1") != "0" and not en_horario(now, hoy_l.isoformat() in gp):
        st.update({"estado": "fuera_de_horario", "mensaje": "El sistema de asistencia solo está disponible de lunes a viernes de 08:00 a 22:00; se muestra la última sincronización."})
        store.save_status(camp, st)
        return st
    blocked = st.get("blocked_until")
    if blocked and now < dt.datetime.fromisoformat(blocked):
        return st                                            # en pausa por 401/403: no se toca la API
    if cli is None:
        if not api.token():
            return _set(camp, st, "sin_token", "Falta configurar ASISTENCIA_API_TOKEN en el servidor.", now)
        cli = api.Client()
    nums = mapping.nums_de(camp)
    if not nums:
        return _set(camp, st, "sin_agentes", "La hoja Agentes de la bitácora todavía no trae No. de Empleado (o el proceso diario aún no regenera los datos); sin eso no se puede filtrar a Conekta."
                    if camp == "conekta" else ("Todavía no hay personas con No. de Empleado en Liderazgo y administración; sin eso no se puede filtrar su asistencia." if camp == "lider" else "La campaña todavía no tiene agentes con No. de Empleado en su layout; sin eso no se puede filtrar su asistencia."), now)

    today = now.astimezone(TZ).date()
    cache = store.load_cache(camp)
    empresa = os.environ.get("ASISTENCIA_API_EMPRESA") or None
    try:
        # 1) cálculo oficial (ventana corta en cada refresco; amplia la primera vez)
        laborable = hoy_l.weekday() < 5                      # sábado y domingo solo se consultan las checadas de las guardias presenciales
        last_asist = st.get("asist_at")
        due = laborable and (not last_asist or not cache.get("days")
               or (now - dt.datetime.fromisoformat(last_asist)).total_seconds() >= _env_int("ASISTENCIA_API_ASIST_SECONDS", 600))
        if due:
            span = _env_int("ASISTENCIA_API_BACKFILL_DIAS", 60) if not cache.get("days") else _env_int("ASISTENCIA_API_LOOKBACK_DIAS", 14)
            desde = today - dt.timedelta(days=span)
            for a, b in api.chunks(desde, today):
                mapping.merge_asistencia(cache, cli.asistencia(a, b, empresa), set(nums))
            mapping.trim(cache, (today - dt.timedelta(days=max(span, _env_int("ASISTENCIA_API_BACKFILL_DIAS", 60)) + 7)).isoformat())
            for num, nm in nums.items():
                if nm and num not in cache["names"]:
                    cache["names"][num] = nm
            cache["desde"], cache["hasta"] = desde.isoformat(), today.isoformat()
            st["asist_at"] = _iso(now)
        # 2) checadas de hoy (incremental)
        if laborable:
            hoy = cache.get("hoy")
            if not hoy or hoy.get("fecha") != today.isoformat():
                hoy = cache["hoy"] = {"fecha": today.isoformat(), "last_id": 0, "p": {}}
            for page in cli.checadas(today, hoy["last_id"], empresa):
                for c in page:
                    with contextlib.suppress(Exception):
                        hoy["last_id"] = max(hoy["last_id"], int(c.get("id") or 0))
                    num = mapping.clean_num(c.get("num"))
                    m = mapping.to_min(c.get("fecha_hora"))
                    if num in nums and m is not None and str(c.get("fecha_hora") or "")[:10] in ("", today.isoformat()):
                        hoy["p"].setdefault(num, []).append(m)
            for num in hoy["p"]:
                hoy["p"][num] = sorted(set(hoy["p"][num]))
        # 3) checadas crudas de los días con guardia presencial (GP): hoy de forma incremental y los días ya pasados una sola vez (cerrado)
        fd = cache.setdefault("finde", {})
        for fecha in sorted(gp):
            reg = fd.get(fecha) or {"last_id": 0, "p": {}, "cerrado": False}
            if reg.get("cerrado"):
                continue
            for page in cli.checadas(dt.date.fromisoformat(fecha), reg["last_id"], empresa):
                for c in page:
                    with contextlib.suppress(Exception):
                        reg["last_id"] = max(reg["last_id"], int(c.get("id") or 0))
                    num = mapping.clean_num(c.get("num"))
                    m = mapping.to_min(c.get("fecha_hora"))
                    if num in nums and m is not None and str(c.get("fecha_hora") or "")[:10] in ("", fecha):
                        reg["p"].setdefault(num, []).append(m)
            for num in reg["p"]:
                reg["p"][num] = sorted(set(reg["p"][num]))
            reg["cerrado"] = fecha < today.isoformat()           # ya pasó el día: esta fue la consulta final
            fd[fecha] = reg
        corte = (today - dt.timedelta(days=70)).isoformat()
        for f in [f for f in fd if f < corte]:
            del fd[f]
        changed = store.save_cache(camp, cache)
        st.pop("blocked_until", None); st["auth_fallos"] = 0
        _set(camp, st, "ok", "Sincronizado con el sistema de asistencia.", now, ok=True)
        log.info("checadas %s: ciclo OK (%d llamadas%s)", camp, cli.calls, ", cambió" if changed else "")
    except api.ApiAuthError as e:
        n = int(st.get("auth_fallos", 0)) + 1
        horas = min(12, 2 ** (n - 1))
        st["auth_fallos"], st["blocked_until"] = n, _iso(now + dt.timedelta(hours=horas))
        _set(camp, st, "auth", f"El sistema de asistencia rechazó el acceso ({e.status}). Se detuvieron las consultas {horas} h para no provocar el bloqueo de IP; avisar a TI (token, vigencia o IP de salida).", now)
        log.error("checadas %s: acceso rechazado (%s); consultas en pausa %s h", camp, e.status, horas)
    except api.ApiUnavailable as e:
        _set(camp, st, "error", str(e) + " Se reintenta en el siguiente ciclo.", now)
        log.warning("checadas %s: %s", camp, e)
    except api.ApiError as e:
        _set(camp, st, "error", str(e), now)
        log.error("checadas %s: %s", camp, e)
    return st


# ------------------------------------------------------------------ hilo de fondo
_stop = threading.Event()
_thread: Optional[threading.Thread] = None


def _leader_lock():
    f = open(os.path.join(store.data_dir(), "sync.leader.lock"), "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def _loop():
    every = max(30, _env_int("ASISTENCIA_API_SYNC_SECONDS", 120))
    log.info("sincronización de checadas activa (cada %s s)", every)
    while not _stop.is_set():
        lk = _leader_lock()
        if lk:
            try:
                compartido: Dict[str, Any] = {"cli": None}
                for camp in campanas():
                    st = store.load_status(camp)
                    try:
                        recent = st.get("try_at") and (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(st["try_at"])).total_seconds() < every * 0.8
                    except ValueError:
                        recent = False
                    if not recent:                    # otro worker ya sincronizó hace poco
                        try:
                            if compartido["cli"] is None and api.token():
                                with contextlib.suppress(Exception):
                                    compartido["cli"] = Compartido(api.Client())
                            run_cycle(camp, cli=compartido["cli"])
                        except Exception:
                            log.exception("checadas %s: error inesperado en el ciclo", camp)
            finally:
                lk.close()
        _stop.wait(every)


def start_background() -> bool:
    """Arranca el hilo si hay token y no está desactivado (ASISTENCIA_API_SYNC=0). Idempotente."""
    global _thread
    if os.environ.get("ASISTENCIA_API_SYNC", "1") == "0" or not api.token():
        return False
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="checadas-sync", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()
