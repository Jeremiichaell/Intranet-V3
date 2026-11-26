"""Actualizar los datos cuando Dirección lo pide (parche 18.18).

Lanza la misma actualización que corre cada hora (`python -m app.cron.daily_refresh`: baja la bitácora de SharePoint y recalcula) sin esperar al timer
ni a la revisión de 5 minutos. Seguridad:
  - Un solo uso a la vez: si ya hay una actualización en marcha (la del timer, la de la revisión o la de otra persona) no se lanza otra.
  - Espera entre usos (ACTUALIZAR_AHORA_SEG, 120 por omisión; 0 la quita), compartida por todos los procesos del servidor mediante un archivo junto a los datos.
  - Si la descarga o el cálculo fallan, la actualización conserva los datos anteriores (así lo hace daily_refresh).
  - Quién la pidió y cuándo queda en el log y en el archivo `.actualizar_ahora.json`.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, Optional

log = logging.getLogger("actualizar_ahora")

GRACIA_SEG = 120                      # si el archivo dice «corriendo» y nadie tiene el candado pasado este tiempo, se da por terminada sin confirmar
MAX_SEG = 900


def espera_seg() -> int:
    try:
        return max(0, int(os.environ.get("ACTUALIZAR_AHORA_SEG", "120")))
    except ValueError:
        return 120


def _carpeta() -> str:
    from app.routers.dashboard import PERIOD_DATA_PATH
    d = os.path.dirname(PERIOD_DATA_PATH) or tempfile.gettempdir()
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        d = tempfile.gettempdir()
    return d


def _ruta(nombre: str) -> str:
    return os.path.join(_carpeta(), nombre)


def en_curso() -> bool:
    """¿Hay una actualización en marcha? Prueba el mismo candado de archivo que usa daily_refresh."""
    f = open(_ruta(".refresh.lock"), "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    else:
        fcntl.flock(f, fcntl.LOCK_UN)
        return False
    finally:
        f.close()


def _leer() -> Dict[str, Any]:
    try:
        with open(_ruta(".actualizar_ahora.json"), "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _guardar(m: Dict[str, Any]) -> None:
    p = _ruta(".actualizar_ahora.json")
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(m, f)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _lanza_real(correo: str) -> None:
    from app.cron.watcher import BACKEND_DIR
    proc = subprocess.Popen([sys.executable, "-m", "app.cron.daily_refresh"], cwd=BACKEND_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def espera() -> None:
        try:
            salida, _ = proc.communicate(timeout=MAX_SEG)
            ok = proc.returncode == 0
        except subprocess.TimeoutExpired:
            proc.kill()
            salida, ok = "", False
        except Exception:                                  # noqa: BLE001
            log.exception("no se pudo seguir la actualización pedida por %s", correo)
            salida, ok = "", False
        m = _leer()
        m.update({"estado": "ok" if ok else "fallo", "fin": time.time()})
        with contextlib.suppress(Exception):
            _guardar(m)
        if ok:
            log.info("actualización pedida por %s: terminó bien", correo)
        else:
            log.error("actualización pedida por %s: falló (%s)", correo, (salida or "")[-400:])

    threading.Thread(target=espera, daemon=True, name="actualizar-ahora").start()


def pedir(correo: str, lanza: Optional[Callable[[str], None]] = None, ahora: Optional[float] = None) -> Dict[str, Any]:
    """Pide una actualización. Devuelve {"estado": "iniciada" | "en_curso" | "espera", "espera": segundos que faltan}."""
    now = time.time() if ahora is None else ahora
    lanza = lanza or _lanza_real
    cerrojo = open(_ruta(".actualizar_ahora.lock"), "a+")
    try:
        fcntl.flock(cerrojo, fcntl.LOCK_EX)                # un solo proceso decide a la vez (hay varios workers)
        if en_curso():
            return {"estado": "en_curso", "espera": 0}
        previa = _leer()
        falta = int(espera_seg() - (now - float(previa.get("t") or 0)))
        if previa.get("t") and falta > 0:
            return {"estado": "espera", "espera": falta}
        _guardar({"t": now, "correo": correo, "estado": "corriendo"})
        try:
            lanza(correo)
        except Exception:                                  # noqa: BLE001
            log.exception("no se pudo lanzar la actualización pedida por %s", correo)
            _guardar({"t": now, "correo": correo, "estado": "fallo", "fin": now})
            raise
        log.info("actualización de datos pedida por %s", correo)
        return {"estado": "iniciada", "espera": 0}
    finally:
        with contextlib.suppress(Exception):
            fcntl.flock(cerrojo, fcntl.LOCK_UN)
        cerrojo.close()


def estado(version: str = "", ahora: Optional[float] = None) -> Dict[str, Any]:
    """Para que la pantalla sepa si sigue corriendo y cuánto falta para poder pedirla otra vez."""
    now = time.time() if ahora is None else ahora
    m = _leer()
    corriendo = en_curso()
    est = m.get("estado")
    if est == "corriendo" and not corriendo:
        if now - float(m.get("t") or 0) < GRACIA_SEG // 4:
            corriendo = True                               # el proceso aún está arrancando y no tomó el candado
        else:
            est = "sin_confirmar"
    t = float(m.get("t") or 0)
    return {"corriendo": corriendo, "estado": est, "espera": max(0, int(espera_seg() - (now - t))) if t else 0, "correo": m.get("correo"), "version": version}
