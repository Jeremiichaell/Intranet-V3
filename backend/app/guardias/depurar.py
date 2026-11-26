"""Depuración manual de fotos y ubicaciones vencidas.

    python -m app.guardias.depurar              solo cuenta cuántas capturas ya cumplieron el plazo
    python -m app.guardias.depurar --aplicar    borra la foto y la ubicación de esas capturas (conserva horas y marcas de verificación)

El plazo es EVIDENCIA_RETENCION_DIAS (90 por omisión). La aplicación ya lo hace sola cada día después de las 03:00 (hora de CDMX); esto sirve para
comprobarlo o correrlo a mano.
"""
from __future__ import annotations

import sys

from app.guardias import store


def main(argv=None) -> int:
    aplicar = "--aplicar" in (argv if argv is not None else sys.argv[1:])
    r = store.depurar_evidencia(aplicar=aplicar)
    if not r["dias"]:
        print("La depuración está apagada (EVIDENCIA_RETENCION_DIAS=0).")
        return 0
    print(f"Plazo: {r['dias']} días (corte {r['corte']} UTC). Capturas con foto o ubicación vencidas: {r['filas']}." + ("" if aplicar else " No se borró nada (usa --aplicar)."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
