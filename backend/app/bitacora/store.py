"""Lotes, filas, cierre de mes y configuración en la base `bitacora`."""
import datetime as dt
import os
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import and_, delete, func, insert, select, update

from app.bitacora import db
from app.bitacora.models import dash_cierre_mes, dash_config, dash_fila, dash_lote, dash_retro

CAMPANA = "conekta"


# ------------------------------------------------------------------ lotes y filas
def crear_lote(modulo: str, archivo: str, mes: str, autor: str, autor_nombre: str, filas: List[Dict[str, Any]],
               resumen: Dict[str, Any], detalle: Optional[str] = None, campana: str = CAMPANA) -> int:
    """Crea un lote con sus filas en una sola transacción. Cada fila: {"clave": str, "datos": dict}."""
    with db.tx() as c:
        r = c.execute(insert(dash_lote).values(campana=campana, modulo=modulo, archivo=archivo, detalle=detalle, mes=mes,
                                              autor=autor, autor_nombre=autor_nombre, estado="aplicado", resumen=resumen))
        lote_id = r.inserted_primary_key[0]
        if filas:
            c.execute(insert(dash_fila), [{"lote_id": lote_id, "modulo": modulo, "clave": f["clave"], "datos": f["datos"]} for f in filas])
    return int(lote_id)


def lote(lote_id: int) -> Optional[Dict[str, Any]]:
    with db.tx() as c:
        r = c.execute(select(dash_lote).where(dash_lote.c.id == lote_id)).mappings().first()
    return _fila_lote(r) if r else None


def _fila_lote(r) -> Dict[str, Any]:
    d = dict(r)
    for k in ("creado_en", "revertido_en"):
        if isinstance(d.get(k), dt.datetime):
            d[k] = d[k].isoformat(timespec="seconds")
    return d


def lotes(campana: str = CAMPANA, limite: int = 200, todas: bool = False) -> List[Dict[str, Any]]:
    """Lotes de una campaña (por omisión Conekta) o, con todas=True, los de todas (Historial de cargas de Jeremy: incluye las altas de campañas)."""
    with db.tx() as c:
        q = select(dash_lote)
        if not todas:
            q = q.where(dash_lote.c.campana == campana)
        rs = c.execute(q.order_by(dash_lote.c.id.desc()).limit(limite)).mappings().all()
    return [_fila_lote(r) for r in rs]


def revertir(lote_id: int, quien: str, nota: Optional[str] = None) -> bool:
    """Marca el lote como revertido. False si no existe o ya estaba revertido."""
    with db.tx() as c:
        r = c.execute(update(dash_lote).where(and_(dash_lote.c.id == lote_id, dash_lote.c.estado == "aplicado"))
                      .values(estado="revertido", revertido_por=quien, revertido_en=func.now(), nota=nota))
        return r.rowcount == 1


def filas_vigentes(modulo: str, campana: str = CAMPANA) -> List[Dict[str, Any]]:
    """Filas de los lotes aplicados de ese módulo, de la carga más antigua a la más reciente (la última gana al mezclar por clave)."""
    with db.tx() as c:
        rs = c.execute(
            select(dash_fila.c.clave, dash_fila.c.datos, dash_fila.c.lote_id, dash_lote.c.creado_en)
            .select_from(dash_fila.join(dash_lote, dash_lote.c.id == dash_fila.c.lote_id))
            .where(and_(dash_lote.c.campana == campana, dash_lote.c.estado == "aplicado", dash_fila.c.modulo == modulo))
            .order_by(dash_fila.c.lote_id, dash_fila.c.id)).mappings().all()
    return [{"clave": r["clave"], "datos": r["datos"], "lote_id": r["lote_id"], "creado_en": r["creado_en"]} for r in rs]


def vigentes_por_clave(modulo: str, campana: str = CAMPANA) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for f in filas_vigentes(modulo, campana):
        out[f["clave"]] = f
    return out


def filas_de_lote(lote_id: int) -> List[Dict[str, Any]]:
    with db.tx() as c:
        rs = c.execute(select(dash_fila.c.clave, dash_fila.c.datos).where(dash_fila.c.lote_id == lote_id).order_by(dash_fila.c.id)).mappings().all()
    return [{"clave": r["clave"], "datos": r["datos"]} for r in rs]


# ------------------------------------------------------------------ cierre de mes
def meses_cerrados(campana: str = CAMPANA) -> List[str]:
    with db.tx() as c:
        rs = c.execute(select(dash_cierre_mes.c.mes).where(and_(dash_cierre_mes.c.campana == campana, dash_cierre_mes.c.reabierto_en.is_(None)))
                       .order_by(dash_cierre_mes.c.mes)).all()
    base = [m.strip() for m in (os.environ.get("BITACORA_CERRADO_HASTA_MES") or "").split(",") if m.strip()]
    meses = set(r[0] for r in rs)
    if base:                                                             # línea base: todos los meses hasta ese (inclusive) se consideran cerrados
        meses |= {m for m in _meses_hasta(base[0])}
    return sorted(meses)


def _meses_hasta(mes: str, desde: str = "2025-01") -> List[str]:
    y, m = int(desde[:4]), int(desde[5:7])
    out = []
    while f"{y}-{m:02d}" <= mes:
        out.append(f"{y}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def cierres(campana: str = CAMPANA) -> Dict[str, Any]:
    """{mes: cuándo se cerró} de los meses cerrados desde el dashboard y no reabiertos (la línea base de BITACORA_CERRADO_HASTA_MES no trae fecha)."""
    with db.tx() as c:
        rs = c.execute(select(dash_cierre_mes.c.mes, dash_cierre_mes.c.cerrado_en).where(and_(dash_cierre_mes.c.campana == campana, dash_cierre_mes.c.reabierto_en.is_(None)))).all()
    return {r[0]: r[1] for r in rs}


def mes_cerrado(mes: str, campana: str = CAMPANA) -> bool:
    return mes in meses_cerrados(campana)


def cerrar_mes(mes: str, quien: str, campana: str = CAMPANA) -> None:
    with db.tx() as c:
        c.execute(delete(dash_cierre_mes).where(and_(dash_cierre_mes.c.campana == campana, dash_cierre_mes.c.mes == mes)))
        c.execute(insert(dash_cierre_mes).values(campana=campana, mes=mes, cerrado_por=quien))


def reabrir_mes(mes: str, quien: str, campana: str = CAMPANA) -> bool:
    with db.tx() as c:
        r = c.execute(update(dash_cierre_mes).where(and_(dash_cierre_mes.c.campana == campana, dash_cierre_mes.c.mes == mes,
                                                          dash_cierre_mes.c.reabierto_en.is_(None))).values(reabierto_por=quien, reabierto_en=func.now()))
        return r.rowcount == 1


# ------------------------------------------------------------------ configuración con vigencia (plantilla contratada)
def config_vigente(clave: str, campana: str = CAMPANA, al: Optional[dt.date] = None) -> Optional[Any]:
    al = al or dt.date.today()
    with db.tx() as c:
        r = c.execute(select(dash_config.c.valor).where(and_(dash_config.c.campana == campana, dash_config.c.clave == clave, dash_config.c.vigente_desde <= al))
                      .order_by(dash_config.c.vigente_desde.desc(), dash_config.c.id.desc()).limit(1)).first()
    return r[0] if r else None


def config_historial(clave: str, campana: str = CAMPANA) -> List[Dict[str, Any]]:
    with db.tx() as c:
        rs = c.execute(select(dash_config).where(and_(dash_config.c.campana == campana, dash_config.c.clave == clave))
                       .order_by(dash_config.c.vigente_desde.desc(), dash_config.c.id.desc())).mappings().all()
    return [{"valor": r["valor"], "vigente_desde": r["vigente_desde"].isoformat(), "autor": r["autor"]} for r in rs]


def poner_config(clave: str, valor: Any, autor: str, vigente_desde: Optional[dt.date] = None, campana: str = CAMPANA) -> None:
    with db.tx() as c:
        c.execute(insert(dash_config).values(campana=campana, clave=clave, valor=valor, vigente_desde=vigente_desde or dt.date.today(), autor=autor))


# ------------------------------------------------------------------ retros
def crear_retro(tipo: str, no_empleado: int, fecha: dt.date, datos: Dict[str, Any], autor: str, campana: str = CAMPANA) -> int:
    with db.retros_tx() as c:
        r = c.execute(insert(dash_retro).values(campana=campana, tipo=tipo, no_empleado=no_empleado, fecha=fecha, datos=datos, autor=autor))
        return int(r.inserted_primary_key[0])


def retros(tipo: str, campana: str = CAMPANA, no_empleado: Optional[int] = None, desde: Optional[dt.date] = None,
           hasta: Optional[dt.date] = None, incluir_anuladas: bool = False) -> List[Dict[str, Any]]:
    q = select(dash_retro).where(and_(dash_retro.c.campana == campana, dash_retro.c.tipo == tipo))
    if not incluir_anuladas:
        q = q.where(dash_retro.c.estado == "guardada")
    if no_empleado is not None:
        q = q.where(dash_retro.c.no_empleado == no_empleado)
    if desde:
        q = q.where(dash_retro.c.fecha >= desde)
    if hasta:
        q = q.where(dash_retro.c.fecha <= hasta)
    with db.retros_tx() as c:
        rs = c.execute(q.order_by(dash_retro.c.fecha.desc(), dash_retro.c.id.desc())).mappings().all()
    out = []
    for r in rs:
        out.append({"id": r["id"], "tipo": r["tipo"], "no_empleado": r["no_empleado"], "fecha": r["fecha"].isoformat(), "estado": r["estado"],
                    "datos": r["datos"], "autor": r["autor"], "creado_en": r["creado_en"].isoformat(timespec="seconds") if r["creado_en"] else None})
    return out


def tipo_de_retro(retro_id: int) -> Optional[str]:
    with db.retros_tx() as c:
        r = c.execute(select(dash_retro.c.tipo).where(dash_retro.c.id == retro_id)).first()
    return r[0] if r else None


def campana_de_retro(retro_id: int) -> Optional[str]:
    with db.retros_tx() as c:
        r = c.execute(select(dash_retro.c.campana).where(dash_retro.c.id == retro_id)).first()
    return r[0] if r else None


def actualizar_retro(retro_id: int, datos: Dict[str, Any], quien: str) -> bool:
    """Reemplaza el contenido de una retro guardada (p. ej. al agregar la minuta a una evaluación que no la tenía). No cambia agente ni fecha."""
    with db.retros_tx() as c:
        r = c.execute(update(dash_retro).where(and_(dash_retro.c.id == retro_id, dash_retro.c.estado == "guardada"))
                      .values(datos=dict(datos, editado_por=quien, editado_en=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds"))))     # editado_en: la edición cuenta como captura más reciente (UTC)
        return r.rowcount == 1


def anular_retro(retro_id: int, quien: str) -> bool:
    with db.retros_tx() as c:
        r = c.execute(update(dash_retro).where(and_(dash_retro.c.id == retro_id, dash_retro.c.estado == "guardada"))
                      .values(estado="anulada", anulada_por=quien, anulada_en=func.now()))
        return r.rowcount == 1


# ------------------------------------------------------------------ retros de asistencia quitadas («x») y restauradas
def _clave_de(d: Dict[str, Any]) -> str:
    return str((d or {}).get("clave") or (d or {}).get("key") or "")


def clave_resuelta(clave: str, campana: str = CAMPANA) -> bool:
    """True si ese evento ya tiene una retro guardada (sola o cubierta por otra) o ya fue quitada."""
    with db.retros_tx() as c:
        rs = c.execute(select(dash_retro.c.datos).where(and_(dash_retro.c.campana == campana, dash_retro.c.tipo == "asistencia",
                                                             dash_retro.c.estado.in_(["guardada", "descartada"])))).all()
    for (d,) in rs:
        if _clave_de(d) == clave or clave in (d or {}).get("cubre", []):
            return True
    return False


def claves_resueltas(campana: str = CAMPANA) -> set:
    with db.retros_tx() as c:
        rs = c.execute(select(dash_retro.c.datos).where(and_(dash_retro.c.campana == campana, dash_retro.c.tipo == "asistencia",
                                                             dash_retro.c.estado.in_(["guardada", "descartada"])))).all()
    out = set()
    for (d,) in rs:
        out.add(_clave_de(d))
        out.update((d or {}).get("cubre", []))
    out.discard("")
    return out


def descartar_retro(no_empleado: int, fecha: dt.date, datos: Dict[str, Any], autor: str, campana: str = CAMPANA) -> int:
    """La retro pendiente se quita de la lista; queda guardada como 'descartada' (quién y cuándo) y no vuelve a generarse."""
    with db.retros_tx() as c:
        r = c.execute(insert(dash_retro).values(campana=campana, tipo="asistencia", no_empleado=no_empleado, fecha=fecha, estado="descartada", datos=datos, autor=autor))
        return int(r.inserted_primary_key[0])


def descartadas(campana: str = CAMPANA) -> List[Dict[str, Any]]:
    with db.retros_tx() as c:
        rs = c.execute(select(dash_retro).where(and_(dash_retro.c.campana == campana, dash_retro.c.tipo == "asistencia", dash_retro.c.estado == "descartada"))
                       .order_by(dash_retro.c.creado_en.desc(), dash_retro.c.id.desc())).mappings().all()
    return [{"id": r["id"], "no_empleado": r["no_empleado"], "fecha": r["fecha"].isoformat(), "datos": r["datos"], "autor": r["autor"],
             "creado_en": r["creado_en"].isoformat(timespec="seconds") if r["creado_en"] else None} for r in rs]


def restaurar_retro(retro_id: int, quien: str) -> bool:
    """Devuelve una retro quitada a Pendientes (la fila pasa a 'restaurada'; anulada_por/anulada_en guardan quién y cuándo)."""
    with db.retros_tx() as c:
        r = c.execute(update(dash_retro).where(and_(dash_retro.c.id == retro_id, dash_retro.c.estado == "descartada"))
                      .values(estado="restaurada", anulada_por=quien, anulada_en=func.now()))
        return r.rowcount == 1
