"""Mis pendientes y Mis KPIs del agente (parche 19.2.0).

Los pendientes de cada agente salen de la hoja «Tickets Diarios» de la bitácora (En Espera o Escalado, sin fecha de cierre). El agente marca cada uno:
  · cerrado    cuenta como resuelto en Pendientes y Producción (y en el descargable del Historial de cargas) sin tocar el libro real;
  · espera     sigue en espera, con la nota del agente;
  · escalado   pasa a escalado.
Lo marcado se guarda en `auxiliares_pendientes.json` (carpeta de datos de Asistencia; no hay tablas nuevas) y se cruza con la bitácora:
  · `aplicar()` lo aplica a las filas del cálculo (el proceso que actualiza el dashboard y el Excel de pendientes);
  · cuando la bitácora ya trae el cierre, la marca deja de hacer falta y NO se cuenta dos veces (queda como «ya cruzado»).
Los KPIs (Calidad, CSAT, 1ª respuesta y Respuesta final) son los de «KPIs Diarios» del propio agente, con el promedio del equipo para medir cuánto aporta.
El servidor solo entrega al agente lo suyo (se toma de su sesión) y los promedios del equipo, sin nombres.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.asistencia import store as astore

log = logging.getLogger("aux.pendientes")

ESTADOS = ("cerrado", "espera", "escalado")
ESTATUS_DE = {"cerrado": "Resuelto", "espera": "En Espera", "escalado": "Escalado"}
ABIERTOS = ("En Espera", "Escalado")
TZ = ZoneInfo("America/Mexico_City")
TTL_LIBRO = 120                                                           # segundos que se reutiliza la lectura del libro (es pesada)
MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]
KPIS = ("calidad", "csat", "r1", "rf")
COL = {"calidad": "Calidad (%)", "csat": "CSAT (%)", "r1": "1ª Respuesta (seg)", "rf": "Respuesta Final (min)"}
_lock = threading.Lock()
_cache: Dict[str, Any] = {}


class Error(Exception):
    """Mensaje para la persona (se muestra tal cual)."""


# ------------------------------------------------------------------ lo marcado por los agentes
def _ruta() -> str:
    return os.path.join(astore.data_dir(), "auxiliares_pendientes.json")


def _leer() -> Dict[str, Any]:
    try:
        with open(_ruta(), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("marcas"), dict):
            return d
    except (OSError, ValueError):
        pass
    return {"marcas": {}}


def _guardar(d: Dict[str, Any]) -> None:
    ruta = _ruta()
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, ruta)


def marcas() -> Dict[str, Dict[str, Any]]:
    return _leer()["marcas"]


def fol(v: Any) -> str:
    """El folio como texto estable: 48213, 48213.0 y '48213' son el mismo."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    t = str(v).strip()
    return t[:-2] if t.endswith(".0") and t[:-2].isdigit() else t


def ahora_mx() -> dt.datetime:
    return dt.datetime.now(TZ).replace(tzinfo=None)


def aplicar(tk_idx: Dict[str, int], tk_rows: list) -> int:
    """Aplica lo marcado por los agentes a las filas de «Tickets Diarios» (en su lugar). Solo toca folios que la bitácora todavía tiene abiertos:
    si ya trae el cierre, la marca no cuenta (ya cruzado). Devuelve cuántos folios cambió."""
    m = marcas()
    if not m:
        return 0
    k = tk_idx.get("Folio de Ticket (Conekta)")
    ie, ic = tk_idx.get("Estatus del Ticket"), tk_idx.get("Fecha de Cierre")
    if k is None or ie is None or ic is None:
        return 0
    n = 0
    for i, r in enumerate(tk_rows):
        mk = m.get(fol(r[k]))
        if not mk or r[ic] is not None or (r[ie] not in ABIERTOS and r[ie] not in (None, "")):
            continue
        nuevo = list(r)
        nuevo[ie] = ESTATUS_DE[mk["estado"]]
        if mk["estado"] == "cerrado":
            nuevo[ic] = dt.datetime.fromisoformat(mk["en"])
        tk_rows[i] = nuevo if isinstance(r, list) else tuple(nuevo)
        n += 1
    return n


# ------------------------------------------------------------------ lectura de la bitácora (con un poco de memoria)
def _libro() -> Dict[str, Any]:
    from app.data import pendientes_export as X
    from app.data import pipeline as P
    ruta = X.bitacora_copy_path()
    if not os.path.exists(ruta):
        raise Error("Todavía no hay una copia de la bitácora en el servidor (se crea en la siguiente actualización).")
    mt = os.path.getmtime(ruta)
    with _lock:
        c = _cache.get("libro")
        if c and c["mt"] == mt and time.time() - c["t"] < TTL_LIBRO:
            return c
    tk, kpi = X.hojas_efectivas(ruta)
    try:
        P.integra_tiempos_kpi(kpi[0], kpi[1], kpi[2], tk[1], tk[2])             # los tiempos de respuesta salen de los tickets, como en el dashboard
    except Exception:                                                     # noqa: BLE001
        log.exception("Mis KPIs: no se pudieron integrar los tiempos de respuesta")
    c = {"mt": mt, "t": time.time(), "tk": tk, "kpi": kpi, "P": P, "X": X}
    with _lock:
        _cache["libro"] = c
    return c


def _norm(t: Any) -> str:
    return " ".join(str(t or "").split()).casefold()


def _nombre_de(num: str) -> str:
    from app.guardias import agentes
    return str((agentes.buscar(num) or {}).get("nombre") or "")


def _pendientes_crudos(num: str, c: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Los pendientes abiertos de la bitácora de ese agente, tal cual (sin lo que él haya marcado)."""
    P, X = c["P"], c["X"]
    _h, ix, rows = c["tk"]
    nombre = _norm(_nombre_de(num))
    if not nombre:
        return []
    hoy = ahora_mx().date()
    notas = ix.get(X.NOTAS)
    out = []
    for r in rows:
        if _norm(r[ix["Nombre del Agente"]]) != nombre or r[ix["Fecha de Recepción"]] is None:
            continue
        if not P.es_abierto_al_corte(r, ix, hoy, True):
            continue
        fr = P.d(r[ix["Fecha de Recepción"]])
        est = r[ix["Estatus del Ticket"]] or "En Espera"
        out.append({"folio": fol(r[ix["Folio de Ticket (Conekta)"]]), "sub": (r[ix["Subcategoría de Cierre"]] or "").strip() or None,
                    "cat": r[ix["Categoría (auto)"]] if "Categoría (auto)" in ix else None, "est": est, "recibido": fr.isoformat(),
                    "dias": P.dias_habiles(fr, hoy), "nota": X.limpiar_nota(r[notas]) if notas is not None else None})
    out.sort(key=lambda t: (-t["dias"], t["folio"]))
    return out


def pendientes(num: str) -> Dict[str, Any]:
    """Lo que ve el agente en «Mis pendientes»: sus pendientes (con lo que ya marcó), lo enviado hoy y los tres contadores."""
    c = _libro()
    m = marcas()
    hoy = ahora_mx().date().isoformat()
    abiertos = []
    for t in _pendientes_crudos(num, c):
        mk = m.get(t["folio"])
        if mk and mk.get("num") == num and mk["estado"] == "cerrado":
            continue                                                      # lo cerró el agente: sale de la lista (se ve en «Enviados hoy»)
        if mk and mk.get("num") == num:
            t = dict(t, est=ESTATUS_DE[mk["estado"]], marcado={"estado": mk["estado"], "com": mk["com"], "en": mk["en"]})
        abiertos.append(t)
    enviados = [{"folio": f, "estado": mk["estado"], "com": mk["com"], "en": mk["en"], "cruzado": False}
                for f, mk in m.items() if mk.get("num") == num and str(mk.get("en", ""))[:10] == hoy]
    enviados.sort(key=lambda x: x["en"], reverse=True)
    return {"pendientes": abiertos, "enviados": enviados, "actualizado": dt.datetime.fromtimestamp(c["mt"], TZ).strftime("%Y-%m-%d %H:%M"),
            "conteo": {"espera": sum(1 for t in abiertos if t["est"] != "Escalado"), "cerrados": sum(1 for e in enviados if e["estado"] == "cerrado"),
                       "escalados": sum(1 for t in abiertos if t["est"] == "Escalado")}}


def marcar(num: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Guarda lo que el agente marcó. Cada item: {folio, estado, comentario}. Solo puede marcar sus propios pendientes abiertos."""
    c = _libro()
    mios = {t["folio"]: t for t in _pendientes_crudos(num, c)}
    nombre = _nombre_de(num)
    if not items:
        raise Error("No hay nada que enviar.")
    ahora = ahora_mx().isoformat(timespec="seconds")
    with _lock:
        d = _leer()
        for it in items:
            f, est, com = fol(it.get("folio")), str(it.get("estado") or ""), " ".join(str(it.get("comentario") or "").split())
            if est not in ESTADOS:
                raise Error("Elige Cerrado, Sigue en espera o Escalado.")
            if len(com) < 3:
                raise Error(f"Escribe un comentario para el ticket {f}.")
            if f not in mios and not (d["marcas"].get(f) or {}).get("num") == num:
                raise Error(f"El ticket {f} no está entre tus pendientes.")
            previo = d["marcas"].get(f) or {}
            hist = list(previo.get("hist") or [])
            if previo:
                hist.append({k: previo.get(k) for k in ("estado", "com", "en")})
            d["marcas"][f] = {"folio": f, "estado": est, "com": com[:1000], "num": num, "nombre": nombre, "en": ahora,
                              "previo": (mios.get(f) or {}).get("est") or previo.get("previo"), "sub": (mios.get(f) or {}).get("sub") or previo.get("sub"),
                              "hist": hist}
        _guardar(d)
    log.info("Mis pendientes: %s marcó %d ticket(s)", num, len(items))
    return pendientes(num)


def descarga_filas(desde: Optional[str] = None, hasta: Optional[str] = None) -> Tuple[List[str], List[list]]:
    """Todo lo que los agentes marcaron (para el Excel del Historial de cargas), con si la bitácora ya trae el cierre (columna «Ya cruzado»)."""
    cerrados_en_bitacora = set()
    try:
        c = _libro()
        _h, ix, rows = c["tk"]
        for r in rows:
            if r[ix["Fecha de Cierre"]] is not None or r[ix["Estatus del Ticket"]] == "Resuelto":
                cerrados_en_bitacora.add(fol(r[ix["Folio de Ticket (Conekta)"]]))
    except Error:
        pass
    cols = ["Ticket", "Agente", "No. de empleado", "Subcategoría", "Estatus anterior", "Lo que marcó el agente", "Comentario", "Fecha y hora", "Ya cruzado en la bitácora"]
    nombre = {"cerrado": "Cerrado", "espera": "Sigue en espera", "escalado": "Escalado"}
    filas = []
    for f, mk in marcas().items():
        dia = str(mk.get("en", ""))[:10]
        if (desde and dia < desde) or (hasta and dia > hasta):
            continue
        ya = (f in cerrados_en_bitacora) if mk["estado"] == "cerrado" else None
        filas.append([f, mk.get("nombre"), mk.get("num"), mk.get("sub"), mk.get("previo"), nombre[mk["estado"]], mk.get("com"),
                      mk.get("en", "").replace("T", " "), "—" if ya is None else ("Sí" if ya else "No")])
    filas.sort(key=lambda r: r[7], reverse=True)
    return cols, filas


# ------------------------------------------------------------------ Mis KPIs
def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _media(a: List[float]) -> Optional[float]:
    return sum(a) / len(a) if a else None


def _redondea(k: str, v: Optional[float]) -> Optional[float]:
    if v is None:
        return None
    return round(v, 1) if k in ("calidad", "csat") else int(round(v))


def _pct(k: str, v: float) -> float:
    return v * 100 if k in ("calidad", "csat") and v <= 1.0 else v


def kpis(num: str) -> Dict[str, Any]:
    """Los KPIs del agente por periodo (hoy, semana, mes) con el promedio del equipo y su historia mensual."""
    c = _libro()
    P = c["P"]
    kh, ki, kr = c["kpi"]
    th, ti, tr = c["tk"]
    nombre = _norm(_nombre_de(num))
    filas = []                                                            # (fecha, es_mio, {kpi: valor})
    for r in kr:
        if r[ki["Fecha"]] is None or not r[ki["Nombre del Agente"]]:
            continue
        v = {k: (_pct(k, _num(r[ki[COL[k]]])) if _num(r[ki[COL[k]]]) is not None else None) for k in KPIS if COL[k] in ki}
        filas.append((P.d(r[ki["Fecha"]]), _norm(r[ki["Nombre del Agente"]]) == nombre, v))
    if not filas:
        return {"periodos": {}, "hist": {}, "actualizado": None}
    corte = max(f for f, _m, _v in filas)
    ini = {"hoy": corte, "sem": corte - dt.timedelta(days=corte.weekday()), "mes": corte.replace(day=1)}
    etq = {"hoy": f"{corte.day} de {MESES[corte.month - 1].lower()}", "sem": "esta semana", "mes": MESES[corte.month - 1]}
    tickets = [(P.d(r[ti["Fecha de Recepción"]]), _norm(r[ti["Nombre del Agente"]]) == nombre) for r in tr if r[ti["Fecha de Recepción"]] is not None]
    out = {}
    for p, d0 in ini.items():
        k_out = {}
        for k in KPIS:
            mio = [v[k] for f, m, v in filas if d0 <= f <= corte and m and v.get(k) is not None]
            eq = [v[k] for f, m, v in filas if d0 <= f <= corte and v.get(k) is not None]
            k_out[k] = {"v": _redondea(k, _media(mio)), "eq": _redondea(k, _media(eq))}
        out[p] = {"etq": etq[p], "tk": sum(1 for f, m in tickets if d0 <= f <= corte and m), "N": sum(1 for f, m in tickets if d0 <= f <= corte), "k": k_out}
    hist = {}
    for k in KPIS:
        por_mes = defaultdict(list)
        for f, m, v in filas:
            if m and v.get(k) is not None:
                por_mes[(f.year, f.month)].append(v[k])
        meses = sorted(por_mes)[-6:]
        hist[k] = [{"mes": MESES[mm - 1], "v": _redondea(k, _media(por_mes[(yy, mm)]))} for yy, mm in meses]
    return {"periodos": out, "hist": hist, "actualizado": corte.isoformat()}


def descarga_xlsx(desde: Optional[str] = None, hasta: Optional[str] = None) -> bytes:
    """Excel de lo que los agentes marcaron en «Mis pendientes», para cruzarlo con la bitácora real sin moverla."""
    import io
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from app.xlsx_seguro import proteger_libro
    cols, filas = descarga_filas(desde, hasta)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Marcado por los agentes"
    ws.append(cols)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="F3E3DC")
        c.alignment = Alignment(vertical="center", wrap_text=True)
    for f in filas:
        ws.append(f)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for i, h in enumerate(cols, start=1):
        largo = max([len(str(h))] + [len(str(f[i - 1])) for f in filas[:200] if f[i - 1] is not None])
        ws.column_dimensions[get_column_letter(i)].width = 60 if h == "Comentario" else min(max(12, largo + 2), 45)
    proteger_libro(wb)                                                    # comentarios y nombres que empiezan con = + - @ quedan como texto
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()
