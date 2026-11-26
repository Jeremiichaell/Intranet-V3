"""
Pasa las retros guardadas en el almacén de las guardias (o en un SQLite) a la base `bitacora` cuando ésta ya existe.

    python -m app.bitacora.retros_migrar            # solo muestra cuántas pasaría
    python -m app.bitacora.retros_migrar --aplicar  # las copia

Origen: la base de las guardias (EVIDENCIA_DB_URL) o <ASISTENCIA_DATA_DIR>/guardias.db, o RETROS_ORIGEN_URL si se define.
Destino: BITACORA_DB_URL (debe existir la tabla dash_retro: sql/03_modulos_dashboard.sql). Copia cada fila con sus datos y estado; los ids nuevos los asigna el destino.
No borra nada del origen y se puede repetir: una retro ya copiada (mismo tipo, empleado, fecha, estado, autor y creado_en) no se duplica.
"""
from __future__ import annotations

import os
import sys
from typing import Any, Dict, List

from sqlalchemy import and_, create_engine, insert, select

from app.bitacora import db
from app.bitacora.models import dash_retro


def _origen_url() -> str:
    u = (os.environ.get("RETROS_ORIGEN_URL") or "").strip() or (os.environ.get("EVIDENCIA_DB_URL") or "").strip()
    if u:
        return u
    from app.asistencia import store as astore
    return "sqlite:///" + os.path.join(astore.data_dir(), "guardias.db")


def migrar(origen_url: str | None = None, destino_url: str | None = None, aplicar: bool = False) -> Dict[str, int]:
    origen_url, destino_url = origen_url or _origen_url(), destino_url or db.url()
    if not destino_url:
        raise SystemExit("Falta BITACORA_DB_URL (la base destino).")
    if origen_url == destino_url:
        return {"origen": 0, "copiadas": 0, "ya_estaban": 0}
    eo = create_engine(origen_url, future=True)
    ed = create_engine(destino_url, future=True)
    with eo.connect() as co:
        filas: List[Dict[str, Any]] = [dict(r) for r in co.execute(select(dash_retro).order_by(dash_retro.c.id)).mappings().all()]
    copiadas = ya = 0
    with ed.begin() as cd:
        for f in filas:
            f = dict(f)
            f.pop("id")
            dup = cd.execute(select(dash_retro.c.id).where(and_(dash_retro.c.campana == f["campana"], dash_retro.c.tipo == f["tipo"], dash_retro.c.no_empleado == f["no_empleado"],
                                                                  dash_retro.c.fecha == f["fecha"], dash_retro.c.estado == f["estado"], dash_retro.c.autor == f["autor"],
                                                                  dash_retro.c.creado_en == f["creado_en"]))).first()
            if dup:
                ya += 1
                continue
            if aplicar:
                cd.execute(insert(dash_retro).values(**f))
            copiadas += 1
    return {"origen": len(filas), "copiadas": copiadas, "ya_estaban": ya}


if __name__ == "__main__":
    r = migrar(aplicar="--aplicar" in sys.argv)
    modo = "copiadas" if "--aplicar" in sys.argv else "se copiarían"
    print(f"Retros en el origen: {r['origen']} · {modo}: {r['copiadas']} · ya estaban en bitacora: {r['ya_estaban']}")
