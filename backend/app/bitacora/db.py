"""Conexión a la base `bitacora`. BITACORA_DB_URL, p. ej. 'postgresql+psycopg2:///bitacora' (socket local, sin contraseña, usuario dashinovitz).
Sin la variable, `activo()` es falso y los módulos nuevos no hacen nada."""
import contextlib
import os
import threading
from typing import Iterator, Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, Engine

_lock = threading.Lock()
_engine: Optional[Engine] = None
_url_usada: Optional[str] = None


def url() -> str:
    return (os.environ.get("BITACORA_DB_URL") or "").strip()


def activo() -> bool:
    return bool(url())


def engine() -> Engine:
    global _engine, _url_usada
    u = url()
    if not u:
        raise RuntimeError("BITACORA_DB_URL no está definida.")
    with _lock:
        if _engine is None or _url_usada != u:
            if _engine is not None:
                _engine.dispose()
            kw = {"pool_pre_ping": True}
            if u.startswith("sqlite"):
                kw = {"connect_args": {"check_same_thread": False}}
            _engine = create_engine(u, future=True, **kw)
            _url_usada = u
        return _engine


def reset() -> None:
    """Para pruebas: suelta el motor para que se vuelva a leer BITACORA_DB_URL."""
    global _engine, _url_usada
    with _lock:
        if _engine is not None:
            _engine.dispose()
        _engine, _url_usada = None, None
    retros_reset()


@contextlib.contextmanager
def tx() -> Iterator[Connection]:
    with engine().begin() as c:
        yield c


# ------------------------------------------------------------------ almacén de retros (no depende de que exista la base bitacora)
# Las retros (minutas de calidad, retros de asistencia, «x» y vigilancia de 48 h) viven en la tabla `dash_retro`. Dónde:
#   1. RETROS_DB_URL si está definida;  2. si no, la base `bitacora` (BITACORA_DB_URL);  3. si no, la base de las guardias (EVIDENCIA_DB_URL);
#   4. si no, un SQLite en <ASISTENCIA_DATA_DIR>/guardias.db (el mismo archivo de las guardias).
# Así guardar retros funciona desde hoy y, cuando exista `bitacora`, `python -m app.bitacora.retros_migrar` pasa lo ya guardado.
_rlock = threading.Lock()
_rengines: dict = {}


def retros_url() -> str:
    u = (os.environ.get("RETROS_DB_URL") or "").strip() or url() or (os.environ.get("EVIDENCIA_DB_URL") or "").strip()
    if u:
        return u
    from app.asistencia import store as astore
    return "sqlite:///" + os.path.join(astore.data_dir(), "guardias.db")


def retros_engine() -> Engine:
    from app.bitacora.models import dash_retro
    u = retros_url()
    with _rlock:
        eng = _rengines.get(u)
        if eng is None:
            kw = {"connect_args": {"check_same_thread": False}} if u.startswith("sqlite") else {"pool_pre_ping": True}
            eng = create_engine(u, future=True, **kw)
            try:
                dash_retro.create(eng, checkfirst=True)          # solo esta tabla; en PostgreSQL requiere permiso de crear (o sql/05_retros.sql)
            except Exception:                                    # noqa: BLE001
                import logging
                logging.getLogger("bitacora.db").warning("No se pudo crear dash_retro en %s; se usará si ya existe (sql/05_retros.sql).", u.split("@")[-1])
            _rengines[u] = eng
        return eng


def retros_reset() -> None:
    with _rlock:
        for e in _rengines.values():
            e.dispose()
        _rengines.clear()


@contextlib.contextmanager
def retros_tx() -> Iterator[Connection]:
    with retros_engine().begin() as c:
        yield c
