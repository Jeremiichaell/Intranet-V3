"""
Almacén en disco de las checadas sincronizadas y de las autorizaciones de horas extra.

Carpeta: <ASISTENCIA_DATA_DIR>/checadas  (la misma carpeta de datos del módulo de asistencia, subcarpeta propia).
*** Contiene datos de personal: la carpeta debe tener permisos solo para el usuario del servicio. ***

Archivos por campaña:
  {camp}.json         caché de lo sincronizado (solo personas de ESA campaña; lo demás nunca se guarda)
  {camp}.version      número que sube cuando cambia la caché o una autorización
  {camp}.status.json  estado de la sincronización (última vez OK, último error, bloqueo por 401/403)
  {camp}.auth.json    autorizaciones del supervisor  {"num|AAAA-MM-DD": {estado, min, by, at}}
  {camp}.log.jsonl    bitácora de autorizaciones (quién, cuándo, qué)
Escritura atómica + fcntl.flock, igual que el almacén de asistencia: sirve con varios workers de uvicorn.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import tempfile
from typing import Any, Dict, Optional

from app.asistencia import store as astore


def data_dir() -> str:
    d = os.path.join(astore.data_dir(), "checadas")
    os.makedirs(d, exist_ok=True)
    return d


def _safe(camp: str) -> str:
    if not re.fullmatch(r"[a-z0-9_]{1,40}", camp or ""):
        raise ValueError("campaña inválida")
    return camp


def _p(camp: str, ext: str) -> str:
    return os.path.join(data_dir(), f"{_safe(camp)}.{ext}")


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _write(path: str, obj: Any, raw: bool = False) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(obj if raw else json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _read(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return default


@contextlib.contextmanager
def lock(camp: str):
    with open(_p(camp, "lock"), "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def version(camp: str) -> int:
    try:
        with open(_p(camp, "version"), "r", encoding="utf-8") as f:
            return int(f.read().strip() or 0)
    except (FileNotFoundError, ValueError):
        return 0


def _bump(camp: str) -> int:
    v = version(camp) + 1
    _write(_p(camp, "version"), str(v), raw=True)
    return v


def touch(camp: str) -> int:
    """Sube la versión sin cambiar nada guardado: el navegador del supervisor vuelve a pedir los datos (p. ej. llegó un registro de guardia)."""
    with lock(camp):
        return _bump(camp)


# ---- caché ----
def load_cache(camp: str) -> Dict[str, Any]:
    c = _read(_p(camp, "json"), None)
    return c if isinstance(c, dict) else {"days": {}, "names": {}, "semanales": [], "hoy": None}


def save_cache(camp: str, cache: Dict[str, Any]) -> bool:
    """Guarda solo si cambió el contenido. Devuelve True si hubo cambio (y subió la versión)."""
    with lock(camp):
        old = _read(_p(camp, "json"), None)
        if old == json.loads(json.dumps(cache)):
            return False
        _write(_p(camp, "json"), cache)
        _bump(camp)
        return True


# ---- estado de la sincronización ----
def load_status(camp: str) -> Dict[str, Any]:
    return _read(_p(camp, "status.json"), {}) or {}


def save_status(camp: str, st: Dict[str, Any]) -> None:
    _write(_p(camp, "status.json"), st)


# ---- autorizaciones ----
def load_auth(camp: str) -> Dict[str, Any]:
    return _read(_p(camp, "auth.json"), {}) or {}


def set_auth(camp: str, items, who: str) -> int:
    """items: [(clave 'num|fecha', estado 'ok'|'no'|'', minutos)]. Devuelve la versión nueva."""
    with lock(camp):
        a = load_auth(camp)
        at = now_iso()
        for key, estado, mins in items:
            if estado:
                a[key] = {"estado": estado, "min": int(mins), "by": who, "at": at}
            else:
                a.pop(key, None)
            with open(_p(camp, "log.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": at, "who": who, "key": key, "estado": estado or "revertida", "min": int(mins)}, ensure_ascii=False) + "\n")
        _write(_p(camp, "auth.json"), a)
        return _bump(camp)


def clear_all(camp: str) -> None:
    for ext in ("json", "version", "status.json", "auth.json"):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(_p(camp, ext))
