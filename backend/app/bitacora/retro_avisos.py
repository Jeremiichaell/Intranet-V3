"""
Retros de asistencia: fecha de arranque, pendientes vigilados y aviso por correo (un solo resumen al día) cuando pasan de 48 horas.

Las retros pendientes se calculan en el navegador con lo que se ve en la cuadrícula de Asistencia (una falta injustificada, el 2.º y el 3.er retardo del
mes). Para poder avisar aunque nadie tenga el dashboard abierto, cada vez que un Supervisor o Dirección ve esa lista el navegador la reporta aquí
(POST /api/bitacora/retros/pendientes) y el servidor la guarda en `dash_retro` con tipo 'asistencia_pend' (sin tablas nuevas):

    pendiente  → está en la lista y todavía no se avisó
    avisada    → ya iba en algún resumen diario (sigue pendiente: se vuelve a incluir cada día hasta que se atienda)
    cerrada    → ya no está en la lista (se guardó la minuta, se quitó con la «x» o se corrigió la incidencia)

Cuándo «nace» un pendiente: una falta injustificada, el día siguiente a la falta (el día de hoy todavía se puede corregir); un retardo (2.º o 3.º del mes),
el día del retardo. A las RETRO_AVISO_HORAS (48) de nacer sin guardarse ni quitarse, sale UN correo por retro a ASISTENCIA_NOTIFY_TO (Ramsés y Jeremy por
omisión). Sale UN SOLO correo al día (resumen con todas las retros que siguen vencidas), no uno por retro ni cada vez que se revisa: la marca del último
resumen se guarda en una fila de control de `dash_retro` (tipo 'asistencia_pend', estado 'cerrada', clave '__resumen_diario__'), sin cambiar la base.
`revisar()` corre después de cada reporte y cada hora (L-V) desde el proceso de actualización.

Variables: RETRO_DESDE (2026-11-02: las retros se generan desde esa fecha), RETRO_AVISO_HORAS (48), RETRO_AVISO=off (apaga el correo).
Se guarda en el almacén de retros (db.retros_tx): la base bitacora si existe; si no, la base de las guardias o su SQLite. No depende de BITACORA_DB_URL.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import and_, insert, select, update

from app.bitacora import db, store
from app.bitacora.models import dash_retro

log = logging.getLogger("bitacora.retro_avisos")
TIPO_PEND = "asistencia_pend"
CAMPANA = "conekta"
TZ = ZoneInfo("America/Mexico_City")
_DESDE_DEFECTO = "2026-11-02"
CLAVE_DIA = "__resumen_diario__"          # fila de control: el día del último resumen enviado
ESPERA_ENVIO_MIN = 30                     # un envío «en curso» más viejo que esto se da por perdido


def desde() -> str:
    """Primer día desde el que se generan retros de asistencia (lo anterior no genera pendientes)."""
    v = (os.environ.get("RETRO_DESDE") or _DESDE_DEFECTO).strip()
    try:
        dt.date.fromisoformat(v)
        return v
    except ValueError:
        return _DESDE_DEFECTO


def horas() -> int:
    try:
        return max(1, int(float(os.environ.get("RETRO_AVISO_HORAS", "48"))))
    except ValueError:
        return 48


def aviso_activo() -> bool:
    return os.environ.get("RETRO_AVISO", "").strip().lower() != "off"


def nace(tipo: str, fecha: dt.date) -> dt.date:
    return fecha + dt.timedelta(days=1) if tipo == "faltas" else fecha


def vence(tipo: str, fecha: dt.date) -> dt.datetime:
    return dt.datetime.combine(nace(tipo, fecha), dt.time(0, 0), tzinfo=TZ) + dt.timedelta(hours=horas())


def _ahora(ahora: Optional[dt.datetime]) -> dt.datetime:
    return ahora or dt.datetime.now(TZ)


# ------------------------------------------------------------------ reporte del navegador
def reportar(items: List[Dict[str, Any]], completo: bool, ahora: Optional[dt.datetime] = None, campana: str = CAMPANA) -> Dict[str, int]:
    """Guarda la lista de pendientes que el navegador está viendo. Con `completo` (la cuadrícula ya cargó) cierra los que dejaron de estar."""
    ahora = _ahora(ahora)
    d0 = dt.date.fromisoformat(desde())
    vistos = {it["key"]: it for it in items if it["fecha"] >= d0}
    nuevos = cerrados = 0
    with db.retros_tx() as c:
        rs = c.execute(select(dash_retro).where(and_(dash_retro.c.campana == campana, dash_retro.c.tipo == TIPO_PEND))).mappings().all()
        previos = {r["datos"].get("key"): r for r in rs}
        for k, it in vistos.items():
            datos = {"key": k, "tipo": it["tipo"], "nombre": it["nombre"], "texto": it.get("texto") or "", "visto_en": ahora.isoformat(timespec="seconds")}
            r = previos.get(k)
            if r is None:
                c.execute(insert(dash_retro).values(campana=campana, tipo=TIPO_PEND, no_empleado=it["no_empleado"], fecha=it["fecha"], estado="pendiente",
                                                    datos=dict(datos, nace=nace(it["tipo"], it["fecha"]).isoformat()), autor="navegador"))
                nuevos += 1
            else:
                d = dict(r["datos"], **datos)
                estado = r["estado"]
                if estado == "cerrada":                                   # volvió a aparecer (p. ej. se restauró): cuenta otra vez
                    estado = "pendiente"
                    d.pop("avisado_en", None)
                c.execute(update(dash_retro).where(dash_retro.c.id == r["id"]).values(datos=d, estado=estado, fecha=it["fecha"], no_empleado=it["no_empleado"]))
        if completo:
            for k, r in previos.items():
                if k not in vistos and r["estado"] in ("pendiente", "avisada"):
                    c.execute(update(dash_retro).where(dash_retro.c.id == r["id"]).values(estado="cerrada"))
                    cerrados += 1
    return {"vigilados": len(vistos), "nuevos": nuevos, "cerrados": cerrados}


def vencidas(ahora: Optional[dt.datetime] = None, campana: str = CAMPANA) -> List[Dict[str, Any]]:
    """Pendientes que ya pasaron el plazo y siguen sin minuta ni «x» (incluye las que ya iban en un resumen anterior: se repiten cada día)."""
    ahora = _ahora(ahora)
    with db.retros_tx() as c:
        rs = c.execute(select(dash_retro).where(and_(dash_retro.c.campana == campana, dash_retro.c.tipo == TIPO_PEND, dash_retro.c.estado.in_(("pendiente", "avisada"))))).mappings().all()
    if not rs:
        return []
    resueltas = store.claves_resueltas(campana)
    out = []
    for r in rs:
        d = r["datos"]
        if d.get("key") in resueltas or d.get("key") == CLAVE_DIA:
            continue
        if vence(d.get("tipo", "faltas"), r["fecha"]) <= ahora:
            out.append({"id": r["id"], "no_empleado": r["no_empleado"], "fecha": r["fecha"], **d})
    return out


def vencidas_todas(ahora: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
    """Las vencidas de Conekta y de las campañas dadas de alta desde el dashboard (cada una trae su `campana`). Es lo que lleva el único correo diario."""
    ahora = _ahora(ahora)
    with db.retros_tx() as c:
        camps = {r[0] for r in c.execute(select(dash_retro.c.campana).where(dash_retro.c.tipo == TIPO_PEND).distinct()).all()}
    out: List[Dict[str, Any]] = []
    for k in sorted(camps | {CAMPANA}):
        out += [dict(v, campana=k) for v in vencidas(ahora, k)]
    return out


def _fila_dia(c, campana: str = CAMPANA):
    rs = c.execute(select(dash_retro).where(and_(dash_retro.c.campana == campana, dash_retro.c.tipo == TIPO_PEND))).mappings().all()
    for r in rs:
        if (r["datos"] or {}).get("key") == CLAVE_DIA:
            return r
    return None


def _reclamar_dia(hoy: dt.date, ahora: dt.datetime, campana: str = CAMPANA) -> Optional[int]:
    """Toma el turno de enviar el resumen de hoy. Devuelve el id de la fila de control, o None si hoy ya salió (o lo está enviando otro proceso)."""
    with db.retros_tx() as c:
        r = _fila_dia(c, campana)
        if r is None:
            res = c.execute(insert(dash_retro).values(campana=campana, tipo=TIPO_PEND, no_empleado=0, fecha=hoy, estado="avisando",
                                                      datos={"key": CLAVE_DIA, "dia": None, "inicio": ahora.isoformat(timespec="seconds")}, autor="sistema"))
            return res.inserted_primary_key[0]
        d = r["datos"] or {}
        if d.get("dia") == hoy.isoformat():
            return None                                                   # hoy ya salió el resumen
        if r["estado"] == "avisando":
            try:
                inicio = dt.datetime.fromisoformat(d.get("inicio", ""))
            except ValueError:
                inicio = None
            if inicio is not None and (ahora - inicio) < dt.timedelta(minutes=ESPERA_ENVIO_MIN):
                return None                                               # otro proceso lo está enviando
        cond = and_(dash_retro.c.id == r["id"], dash_retro.c.estado == r["estado"])
        ok = c.execute(update(dash_retro).where(cond).values(estado="avisando", datos=dict(d, inicio=ahora.isoformat(timespec="seconds")))).rowcount == 1
        return r["id"] if ok else None


def _cerrar_dia(fila_id: int, ok: bool, hoy: dt.date, ahora: dt.datetime, lista: List[Dict[str, Any]]) -> None:
    with db.retros_tx() as c:
        r = c.execute(select(dash_retro.c.datos).where(dash_retro.c.id == fila_id)).first()
        d = dict(r[0] if r else {"key": CLAVE_DIA})
        if ok:
            d.update(dia=hoy.isoformat(), enviado_en=ahora.isoformat(timespec="seconds"), retros=len(lista))
            for v in lista:                                               # marca informativa: ya iban en un resumen (siguen pendientes)
                x = c.execute(select(dash_retro.c.datos).where(dash_retro.c.id == v["id"])).first()
                c.execute(update(dash_retro).where(dash_retro.c.id == v["id"]).values(estado="avisada", datos=dict(x[0] if x else {}, avisado_en=ahora.isoformat(timespec="seconds"))))
        c.execute(update(dash_retro).where(dash_retro.c.id == fila_id).values(estado="cerrada", datos=d, fecha=hoy))   # sin éxito: no hay «dia» y se reintenta en la siguiente revisión


def revisar(ahora: Optional[dt.datetime] = None, enviar: Optional[Callable[[List[Dict[str, Any]], dt.datetime], bool]] = None) -> int:
    """Manda, como máximo UNA vez al día, un correo-resumen con todas las retros vencidas que siguen sin atender. Devuelve cuántas retros iban en el correo
    (0 si hoy ya salió, si no hay vencidas o si el envío falló: se reintenta en la siguiente revisión). Nunca lanza."""
    try:
        if not aviso_activo():
            return 0
        ahora = _ahora(ahora)
        lista = vencidas_todas(ahora)
        if not lista:
            return 0
        hoy = ahora.date()
        fila = _reclamar_dia(hoy, ahora)
        if fila is None:
            return 0
        if enviar is None:
            from app.notify import retros as nr
            enviar = nr.notificar_resumen
        ok = False
        try:
            ok = bool(enviar(lista, ahora))
        except Exception:                                    # noqa: BLE001
            log.exception("resumen diario de retros vencidas: no se pudo enviar el correo")
        _cerrar_dia(fila, ok, hoy, ahora, lista)
        return len(lista) if ok else 0
    except Exception:                                        # noqa: BLE001
        log.exception("retro_avisos.revisar falló")
        return 0
