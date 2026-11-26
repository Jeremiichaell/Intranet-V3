"""Validación de la evidencia que manda el navegador (foto JPEG en data URL + coordenadas). No guarda nada: eso lo hace store.py."""
from __future__ import annotations

import base64
import re
from typing import Any, Optional, Tuple

from app.guardias.store import MAX_FOTO_BYTES

MIN_FOTO_BYTES = 4_000
_RE = re.compile(r"^data:(image/jpeg);base64,([A-Za-z0-9+/=\s]+)$")


class EvidenciaError(ValueError):
    pass


def foto(data_url: Any) -> Tuple[bytes, str]:
    m = _RE.match(str(data_url or ""))
    if not m:
        raise EvidenciaError("Falta la foto. Permite el acceso a la cámara y vuelve a intentar.")
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except Exception:                                           # noqa: BLE001
        raise EvidenciaError("La foto no es válida.")
    if not raw.startswith(b"\xff\xd8") or len(raw) < MIN_FOTO_BYTES:
        raise EvidenciaError("La foto no es válida.")
    if len(raw) > MAX_FOTO_BYTES:
        raise EvidenciaError("La foto es demasiado pesada.")
    return raw, m.group(1)


def ubicacion(lat: Any, lon: Any, precision: Any = None) -> Tuple[float, float, Optional[float]]:
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        raise EvidenciaError("Falta la ubicación. Permite el acceso a tu ubicación y vuelve a intentar.")
    if not (-90 <= la <= 90 and -180 <= lo <= 180) or (la == 0 and lo == 0):
        raise EvidenciaError("La ubicación no es válida.")
    try:
        pr = float(precision) if precision is not None else None
    except (TypeError, ValueError):
        pr = None
    return la, lo, (pr if pr is not None and 0 <= pr < 1e7 else None)
