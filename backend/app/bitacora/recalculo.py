"""Recalcula period_data.json con la copia de la bitácora que deja el cron + la capa de cargas del dashboard."""
import fcntl
import logging
import os
import tempfile
from typing import Any, Dict

log = logging.getLogger("bitacora.recalculo")


def copia_excel() -> str:
    from app.data.pendientes_export import bitacora_copy_path
    return bitacora_copy_path()


def hay_copia() -> bool:
    return os.path.exists(copia_excel())


def recalcular() -> Dict[str, Any]:
    """Vuelve a calcular y reemplaza period_data.json (atómico). Espera si el cron está corriendo. Lanza FileNotFoundError si el cron
    todavía no ha dejado la copia de la bitácora."""
    from app.data.pipeline import build_period_data
    from app.routers.dashboard import PERIOD_DATA_PATH
    src = copia_excel()
    if not os.path.exists(src):
        raise FileNotFoundError(f"Todavía no hay copia de la bitácora ({src}); el proceso de actualización debe correr al menos una vez.")
    carpeta = os.path.dirname(PERIOD_DATA_PATH) or tempfile.gettempdir()
    os.makedirs(carpeta, exist_ok=True)
    with open(os.path.join(carpeta, ".refresh.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        res = build_period_data(src, out_path=PERIOD_DATA_PATH)
    log.info("period_data recalculado (%d periodos)", len(res["periods"]))
    return {"periodos": len(res["periods"])}


# ------------------------------------------------------------------ recalcular sin hacer esperar a quien guardó (retros de calidad, parche 18.20)
import threading  # noqa: E402

_estado = {"corriendo": False, "otra_vez": False, "hilo": None}
_cerrojo = threading.Lock()


def _corre() -> None:
    while True:
        try:
            recalcular()
        except Exception:                                                          # noqa: BLE001
            log.exception("recalcular en segundo plano")
        with _cerrojo:
            if _estado["otra_vez"]:
                _estado["otra_vez"] = False
                continue
            _estado["corriendo"] = False
            return


def recalcular_en_segundo_plano() -> bool:
    """Pide un recálculo y regresa de inmediato. Si ya hay uno corriendo, pide uno más al terminar (así lo último que se guardó siempre entra)."""
    if not hay_copia():
        return False
    with _cerrojo:
        if _estado["corriendo"]:
            _estado["otra_vez"] = True
            return True
        _estado["corriendo"] = True
        t = threading.Thread(target=_corre, daemon=True, name="recalcular-calidad")
        _estado["hilo"] = t
    t.start()
    return True


def esperar_segundo_plano(timeout: float = 60.0) -> None:
    """Para las pruebas: espera a que termine el recálculo pedido."""
    t = _estado.get("hilo")
    if t is not None:
        t.join(timeout)
