"""Migración de la bitácora de Excel a la base (parche 18.19).

Copia a la base, como cargas (lotes con historial, autor y «deshacer»), todo lo operativo que hoy vive en el Excel:
Agentes, Tipificaciones, KPIs Diarios, Tickets Diarios y Calidad Interna (Experts y Tech Champs).

  - Solo entra lo que la base todavía no tiene: si una llave ya fue cargada desde el dash, esa carga manda (el Excel nunca la pisa).
  - Tickets: la llave es el folio. Si el Excel trae varios renglones del mismo folio, entra el último (se avisa cuáles).
  - Nada se borra del Excel. Lo que no se pueda migrar (agente que no está en el catálogo, folio no numérico, fecha ilegible) se lista aparte.
  - Se puede repetir: solo agrega lo que falte.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from app.bitacora import db, fuente, overlay, store

log = logging.getLogger("bitacora.migrar")

ARCHIVO = "Migración desde la bitácora (Excel)"
MAX_INCIDENCIAS = 200


# ------------------------------------------------------------------ valores del Excel -> JSON
def _jv(v):
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if (v.hour, v.minute, v.second) == (0, 0, 0) else v.isoformat(timespec="minutes")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.time):
        return v.strftime("%H:%M")
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str):
        return v.strip() or None
    return v


def _iso(v) -> Optional[str]:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(v))
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def _entero(v) -> Optional[int]:
    t = overlay._num(v)
    return int(t) if re.match(r"^\d+$", t) else None


def _filas(wb, hoja: str):
    if hoja not in wb.sheetnames:
        return [], {}, []
    ws = wb[hoja]
    head = [c.value for c in ws[1]]
    ix, rows = {h: i for i, h in enumerate(head) if h}, [r for r in ws.iter_rows(min_row=2, values_only=True)]
    if hoja == "Tickets Diarios":                                       # parche 18.29: layout nuevo -> nombres de siempre
        from app.data import pipeline as _p
        return _p.normaliza_tickets(head, ix, rows)
    return head, ix, rows


def _vacia(r) -> bool:
    return all(c in (None, "") for c in r)


# ------------------------------------------------------------------ extracción del libro de Excel
def extraer(wb) -> Dict[str, Any]:
    """Lee el libro y arma lo que se guardaría en la base: {'kpis': {clave: datos}, 'tickets': {...}, 'calidad': {...}, 'agentes': [...], 'tipifs': [...], 'incidencias': [...]}."""
    inc: List[Dict[str, Any]] = []
    cuenta: Counter = Counter()

    def avisa(hoja: str, fila: int, motivo: str) -> None:
        cuenta[(hoja, motivo)] += 1
        if len(inc) < MAX_INCIDENCIAS:
            inc.append({"hoja": hoja, "fila": fila, "motivo": motivo})

    agentes, _ = overlay.catalogos(wb)
    por_nombre = {a["n"]: k for k, a in agentes.items()}
    out: Dict[str, Any] = {"kpis": {}, "tickets": {}, "calidad": {}, "agentes": [], "tipifs": [], "agentes_cols": [], "tipifs_cols": [], "repetidos": {"tickets": [], "kpis": 0, "calidad": 0}}

    # --- catálogos (se guardan tal cual, renglón por renglón)
    for hoja, k_cols, k_filas in (("Agentes", "agentes_cols", "agentes"), ("Tipificaciones", "tipifs_cols", "tipifs")):
        head, ix, rows = _filas(wb, hoja)
        out[k_cols] = [h for h in head if h]
        for r in rows:
            if _vacia(r):
                continue
            out[k_filas].append({h: _jv(r[i]) for h, i in ix.items() if i < len(r)})

    # --- KPIs
    head, ix, rows = _filas(wb, "KPIs Diarios")
    for n, r in enumerate(rows, start=2):
        if _vacia(r):
            continue
        f, nom = _iso(r[ix["Fecha"]]) if "Fecha" in ix else None, str(r[ix["Nombre del Agente"]] or "").strip() if "Nombre del Agente" in ix else ""
        if not f:
            avisa("KPIs Diarios", n, "Sin fecha o fecha ilegible"); continue
        emp = por_nombre.get(nom)
        if not emp:
            avisa("KPIs Diarios", n, "El agente no está en el catálogo de Agentes"); continue
        g = lambda h: _jv(r[ix[h]]) if h in ix else None
        k = f"{f}|{emp}"
        if k in out["kpis"]:
            out["repetidos"]["kpis"] += 1
        out["kpis"][k] = {"fecha": f, "emp": emp, "nom": nom, "tipo": g("Tipo de Agente (auto)") or agentes[emp]["t"], "cal": g("Calidad (%)"), "cs": g("CSAT (%)"),
                          "r1": g("1ª Respuesta (seg)"), "rf": g("Respuesta Final (min)"), "notas": g("Notas")}

    # --- Tickets (llave = folio; el último renglón manda)
    head, ix, rows = _filas(wb, "Tickets Diarios")
    folios: Dict[int, List[int]] = {}
    for n, r in enumerate(rows, start=2):
        if _vacia(r):
            continue
        g = lambda h: r[ix[h]] if h in ix else None
        folio = _entero(g("Folio de Ticket (Conekta)"))
        if folio is None:
            avisa("Tickets Diarios", n, "Folio vacío o no numérico"); continue
        fecha = _iso(g("Fecha de Recepción"))
        if not fecha:
            avisa("Tickets Diarios", n, "Sin fecha de recepción"); continue
        nom = str(g("Nombre del Agente") or "").strip()
        emp = por_nombre.get(nom)
        if not emp:
            avisa("Tickets Diarios", n, "El agente no está en el catálogo de Agentes"); continue
        folios.setdefault(folio, []).append(n)
        out["tickets"][str(folio)] = {
            "idt": _jv(g("ID de Ticket")), "flle": _iso(g("Fecha de Llegada del Ticket")), "hlle": overlay._hhmm_celda(g("Hora de Llegada del Ticket")), "fecha": fecha,
            "hora": overlay._hhmm_celda(g("Hora de Recepción")), "folio": folio, "emp": emp, "nom": nom, "tipo": _jv(g("Tipo de Agente (auto)")) or agentes[emp]["t"],
            "sub": _jv(g("Subcategoría de Cierre")), "catg": _jv(g("Categoría (auto)")), "sla": _jv(g("SLA Esperado (auto)")), "est": _jv(g("Estatus del Ticket")),
            "fcie": _iso(g("Fecha de Cierre")), "hcie": overlay._hhmm_celda(g("Hora de Cierre")), "notas": _jv(g("Notas"))}
    out["repetidos"]["tickets"] = [{"folio": f, "filas": ns} for f, ns in sorted(folios.items()) if len(ns) > 1]

    # --- Calidad
    for part, hoja, crit in (("caltc", "Calidad Interna - Tech Champs", overlay.CAL_TECH_HEAD), ("calex", "Calidad Interna - Experts", overlay.CAL_EXPERTS_HEAD)):
        head, ix, rows = _filas(wb, hoja)
        for n, r in enumerate(rows, start=2):
            if _vacia(r):
                continue
            g = lambda h: r[ix[h]] if h in ix else None
            f, nom, tk = _iso(g("Fecha")), str(g("Nombre del Agente") or "").strip(), overlay._num(g("ID de Ticket"))
            if not f:
                avisa(hoja, n, "Sin fecha o fecha ilegible"); continue
            if not tk:
                avisa(hoja, n, "Sin ID de Ticket"); continue
            emp = por_nombre.get(nom)
            if not emp:
                avisa(hoja, n, "El agente no está en el catálogo de Agentes"); continue
            c = []
            for h in crit:
                x = str(g(h) or "").strip().lower()
                c.append(True if x in ("sí", "si", "s") else (False if x == "no" else None))
            k = f"{part}|{f}|{emp}|{tk}"
            if k in out["calidad"]:
                out["repetidos"]["calidad"] += 1
            out["calidad"][k] = {"part": part, "fecha": f, "emp": emp, "nom": nom, "tipo": _jv(g("Tipo de Agente (auto)")) or agentes[emp]["t"], "tk": int(tk) if tk.isdigit() else tk,
                                 "c": c, "punt": _jv(g("Puntaje Ponderado (%)")), "ev": None, "evn": _jv(g("Nombre del Evaluador")), "notas": _jv(g("Notas"))}
    out["incidencias"] = inc
    out["incidencias_total"] = sum(cuenta.values())
    out["incidencias_por_motivo"] = [{"hoja": h, "motivo": m, "n": n} for (h, m), n in sorted(cuenta.items())]
    return out


# ------------------------------------------------------------------ lo que falta migrar (la base manda sobre el Excel)
def pendiente(ext: Dict[str, Any], cap: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Lo extraído menos lo que la base ya tiene. Si el catálogo de Agentes/Tipificaciones ya está en la base no se vuelve a copiar."""
    cap = overlay.capa() if cap is None else cap
    nuevo = {m: {k: v for k, v in ext[m].items() if k not in cap.get(m, {})} for m in ("kpis", "tickets", "calidad")}
    nuevo["agentes"] = [] if fuente.catalogo_agentes() else ext["agentes"]
    nuevo["tipifs"] = [] if fuente.catalogo_tipificaciones() else ext["tipifs"]
    return nuevo


def conteos(ext: Dict[str, Any], nuevo: Dict[str, Any], cap: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    return {m: {"excel": len(ext[m]), "base": len(cap.get(m, {})), "a_migrar": len(nuevo[m])} for m in ("kpis", "tickets", "calidad")} | {
        "agentes": {"excel": len(ext["agentes"]), "base": len(fuente.catalogo_agentes()), "a_migrar": len(nuevo["agentes"])},
        "tipificaciones": {"excel": len(ext["tipifs"]), "base": len(fuente.catalogo_tipificaciones()), "a_migrar": len(nuevo["tipifs"])}}


# ------------------------------------------------------------------ ejecutar
def _mes_de(filas: Dict[str, Dict[str, Any]], hoy: dt.date) -> str:
    ms = [d["fecha"][:7] for d in filas.values() if d.get("fecha")]
    return max(ms) if ms else hoy.isoformat()[:7]


def ejecutar(wb, quien: str, quien_nombre: str, hoy: Optional[dt.date] = None) -> Dict[str, Any]:
    """Guarda en la base lo que falta. Devuelve {'lotes': [...], 'conteos': {...}}. No recalcula (lo hace quien llama)."""
    hoy = hoy or dt.date.today()
    cap = overlay.capa()
    ext = extraer(wb)
    nuevo = pendiente(ext, cap)
    c = conteos(ext, nuevo, cap)
    lotes: List[int] = []
    for modulo, etiqueta in (("kpis", "KPIs Diarios"), ("tickets", "Tickets Diarios"), ("calidad", "Calidad Interna")):
        filas = [{"clave": k, "datos": d} for k, d in nuevo[modulo].items()]
        if filas:
            lotes.append(store.crear_lote(modulo, ARCHIVO, _mes_de(nuevo[modulo], hoy), quien, quien_nombre, filas,
                                          {"cargadas": len(filas), "omitidas": 0, "errores": 0, "migracion": True}, detalle=f"Migración de {etiqueta}: {len(filas)} {'fila' if len(filas) == 1 else 'filas'} del Excel"))
    for modulo, k_filas, k_cols, clave_cols, etiqueta in ((fuente.MOD_AGENTES, "agentes", "agentes_cols", "agentes_columnas", "Agentes"),
                                                          (fuente.MOD_TIPIFS, "tipifs", "tipifs_cols", "tipificaciones_columnas", "Tipificaciones")):
        if nuevo[k_filas]:
            filas = [{"clave": f"{i:05d}", "datos": {"v": v}} for i, v in enumerate(nuevo[k_filas], start=1)]
            lotes.append(store.crear_lote(modulo, ARCHIVO, hoy.isoformat()[:7], quien, quien_nombre, filas,
                                          {"cargadas": len(filas), "omitidas": 0, "errores": 0, "migracion": True}, detalle=f"Migración de {etiqueta}: {len(filas)} {'fila' if len(filas) == 1 else 'filas'} del Excel"))
            store.poner_config(clave_cols, ext[k_cols], quien)
    log.info("migración de la bitácora a la base por %s: %s", quien, c)
    return {"lotes": lotes, "conteos": c, "repetidos": ext["repetidos"], "incidencias_total": ext["incidencias_total"]}


# ------------------------------------------------------------------ comparar lo que calcula el dash con el Excel contra lo que calcularía con la base
def _secciones(res: Dict[str, Any]) -> Dict[str, str]:
    out = {}
    for k, p in (res.get("periods") or {}).items():
        if isinstance(p, dict):
            for sec, val in p.items():
                out[f"{k}|{sec}"] = json.dumps(val, sort_keys=True, default=str, ensure_ascii=False)
    return out


def comparar(path: str, ext: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Calcula period_data dos veces con la misma copia del Excel: (A) como hoy y (B) con la base de fuente tras migrar (en memoria, sin guardar nada).
    Devuelve cuántos periodos y secciones salen iguales y la lista de las diferentes."""
    import openpyxl

    from app.data import pipeline
    wb = openpyxl.load_workbook(path, data_only=True)
    ext = ext or extraer(wb)
    cap_actual = overlay.capa()
    nuevo = pendiente(ext, cap_actual)
    cap_b = {m: {**cap_actual.get(m, {}), **nuevo[m]} for m in ("kpis", "tickets", "calidad")}
    cap_b["altas"] = cap_actual.get("altas", {})
    A = pipeline.build_period_data(path, out_path=None, overlay=cap_actual if cap_actual else False)
    wbB = openpyxl.load_workbook(path, data_only=True)
    _simular_base(wbB, cap_b, ext, nuevo)
    B = pipeline.build_period_data(path, out_path=None, overlay=cap_b, wb=wbB)
    sa, sb = _secciones(A), _secciones(B)
    claves = sorted(set(sa) | set(sb))
    dif = [k for k in claves if sa.get(k) != sb.get(k)]
    periodos = sorted({k.split("|")[0] for k in claves})
    return {"periodos": len(periodos), "secciones": len(claves), "iguales": len(claves) - len(dif), "diferentes": len(dif),
            "diferencias": [{"periodo": k.split("|")[0], "seccion": k.split("|")[1]} for k in dif[:60]],
            "periodos_con_diferencia": sorted({k.split("|")[0] for k in dif})[:60]}


def _simular_base(wb, cap_b, ext, nuevo) -> None:
    """Arma en `wb` las hojas de operación como quedarían tras migrar, sin tocar la base."""
    cat_a = (nuevo["agentes"] or fuente.catalogo_agentes(), nuevo["tipifs"] or fuente.catalogo_tipificaciones())
    orig_a, orig_t = fuente.catalogo_agentes, fuente.catalogo_tipificaciones
    orig_cols = fuente.columnas
    try:
        fuente.catalogo_agentes, fuente.catalogo_tipificaciones = (lambda: cat_a[0]), (lambda: cat_a[1])
        fuente.columnas = lambda modulo, por_omision: (ext["agentes_cols"] if modulo == fuente.MOD_AGENTES else ext["tipifs_cols"]) or por_omision
        fuente.a_base(wb, cap_b)
    finally:
        fuente.catalogo_agentes, fuente.catalogo_tipificaciones, fuente.columnas = orig_a, orig_t, orig_cols


# ------------------------------------------------------------------ revisión en segundo plano (la comparación calcula dos veces: puede tardar)
def _ruta(nombre: str) -> str:
    from app.routers.dashboard import PERIOD_DATA_PATH
    d = os.path.dirname(PERIOD_DATA_PATH) or tempfile.gettempdir()
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, nombre)


def leer_vista() -> Dict[str, Any]:
    try:
        with open(_ruta(".migracion_vista.json"), "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _guardar_vista(m: Dict[str, Any]) -> None:
    p = _ruta(".migracion_vista.json")
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".tmp_")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, default=str)
    os.replace(tmp, p)


def _revisar(path: str, quien: str) -> None:
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True)
        ext = extraer(wb)
        cap = overlay.capa()
        nuevo = pendiente(ext, cap)
        v = {"estado": "comparando", "t": time.time(), "quien": quien, "conteos": conteos(ext, nuevo, cap), "repetidos": ext["repetidos"],
             "incidencias": ext["incidencias"], "incidencias_total": ext["incidencias_total"], "incidencias_por_motivo": ext["incidencias_por_motivo"]}
        _guardar_vista(v)
        v["comparacion"] = comparar(path, ext)
        v["estado"] = "listo"
        v["fin"] = time.time()
        _guardar_vista(v)
    except Exception as e:                                                   # noqa: BLE001
        log.exception("revisión de la migración")
        _guardar_vista({"estado": "fallo", "t": time.time(), "quien": quien, "error": str(e)[:300]})


def revisar_en_segundo_plano(path: str, quien: str) -> bool:
    """Lanza la revisión (extracción + comparación). False si ya hay una corriendo."""
    v = leer_vista()
    if v.get("estado") in ("revisando", "comparando") and time.time() - float(v.get("t") or 0) < 900:
        return False
    _guardar_vista({"estado": "revisando", "t": time.time(), "quien": quien})
    threading.Thread(target=_revisar, args=(path, quien), daemon=True, name="migracion-revisar").start()
    return True
