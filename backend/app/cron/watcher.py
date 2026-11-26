"""
Actualización cuando se mueve la bitácora.

Además del proceso por hora (systemd, L-V de 7 a 21 h), la aplicación revisa cada BITACORA_WATCH_SEG segundos (300 por omisión) la fecha de
modificación de la bitácora en SharePoint (Graph, sin descargarla). Si cambió desde la última vez, lanza la misma actualización que el proceso por
hora (`python -m app.cron.daily_refresh`, en otro proceso para no cargar al servidor web) y los dashboards abiertos avisan «Hay datos nuevos».
  - BITACORA_WATCH=off          apaga la revisión; BITACORA_WATCH_SEG (300) cada cuánto; BITACORA_WATCH_HORAS="6-22" horas (CDMX) en que revisa.
  - La primera vez solo recuerda el estado actual (no actualiza): el proceso por hora ya cubre eso.
  - Si la actualización falla, no se recuerda el cambio y se reintenta en el siguiente ciclo.
  - Un candado de archivo hace que solo un worker revise; y la actualización tiene su propio candado (no se encima con la del proceso por hora).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

log = logging.getLogger("bitacora.watch")
_stop = threading.Event()
_thread: Optional[threading.Thread] = None
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def activo() -> bool:
    return os.environ.get("BITACORA_WATCH", "").strip().lower() != "off" and cada_seg() > 0


def cada_seg() -> int:
    try:
        return max(0, int(float(os.environ.get("BITACORA_WATCH_SEG", "300"))))
    except ValueError:
        return 300


def _horas() -> Tuple[int, int]:
    try:
        a, b = os.environ.get("BITACORA_WATCH_HORAS", "6-22").split("-")
        return int(a), int(b)
    except ValueError:
        return 6, 22


def en_horario(now: Optional[dt.datetime] = None) -> bool:
    now = now or dt.datetime.now(ZoneInfo("America/Mexico_City"))
    a, b = _horas()
    return a <= now.hour < b


def _marca_path() -> str:
    from app.routers.dashboard import PERIOD_DATA_PATH
    d = os.path.dirname(PERIOD_DATA_PATH) or tempfile.gettempdir()
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, ".bitacora_marca.json")


def _leer_marca() -> Dict[str, Any]:
    try:
        with open(_marca_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _guardar_marca(m: Dict[str, Any]) -> None:
    p = _marca_path()
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(m, f)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _actualiza() -> bool:
    """Lanza la actualización completa (la misma del proceso por hora). True si terminó bien."""
    r = subprocess.run([sys.executable, "-m", "app.cron.daily_refresh"], cwd=BACKEND_DIR, capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        log.error("la actualización lanzada por el cambio de la bitácora falló (código %s): %s", r.returncode, (r.stderr or r.stdout)[-400:])
        return False
    return True


def revisar(meta_fn=None, actualiza_fn=None) -> str:
    """Una revisión. Devuelve 'primera', 'sin_cambio', 'actualizada' o 'fallo'. Las funciones se pueden inyectar (pruebas)."""
    if meta_fn is None:
        from app.graph.sharepoint import file_meta as meta_fn
    actualiza_fn = actualiza_fn or _actualiza
    try:
        meta = meta_fn()
    except Exception:                                      # noqa: BLE001
        log.warning("no se pudo consultar la bitácora en SharePoint", exc_info=True)
        return "fallo"
    firma = {"modificado": meta.get("modificado"), "size": meta.get("size"), "etag": meta.get("etag")}
    previa = _leer_marca()
    if not previa:
        _guardar_marca(dict(firma, revisada=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")))
        return "primera"
    if all(previa.get(k) == firma[k] for k in firma):
        return "sin_cambio"
    if not actualiza_fn():
        return "fallo"
    _guardar_marca(dict(firma, revisada=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")))
    log.info("bitácora modificada (%s): datos actualizados", firma.get("modificado"))
    return "actualizada"


def _leader() -> Optional[Any]:
    d = os.path.dirname(_marca_path())
    f = open(os.path.join(d, ".bitacora_watch.lock"), "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def _loop() -> None:
    log.info("revisión de la bitácora activa (cada %s s, de %s a %s h)", cada_seg(), *_horas())
    while not _stop.is_set():
        if en_horario():
            lk = _leader()
            if lk:
                try:
                    revisar()
                except Exception:                          # noqa: BLE001
                    log.exception("revisión de la bitácora: error inesperado")
                finally:
                    lk.close()
        _stop.wait(max(60, cada_seg()))


def start_background() -> bool:
    global _thread
    if not activo() or os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    try:
        from app.config import config
        if not (config.entra.client_secret and config.sharepoint.drive_id):
            return False                                   # sin credenciales de Graph no hay nada que revisar
    except Exception:                                      # noqa: BLE001
        return False
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="bitacora-watch", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()
