"""De dónde salen los datos operativos: del Excel de SharePoint (como hasta ahora) o de la base (parche 18.19).

Operación = Agentes, Tipificaciones, KPIs Diarios, Tickets Diarios y Calidad Interna (Experts y Tech Champs). Las hojas administrativas
(Rentabilidad y Contrato, Licencias, Inventario, Otros Costos, Facturación) siguen leyéndose del Excel hasta que tengan su propio flujo de carga.

  fuente = "excel"  el Excel manda y lo cargado en el dash se mezcla encima (la última carga de cada llave gana). Es el comportamiento anterior.
  fuente = "base"   las cinco hojas de operación se arman SOLO con lo guardado en la base; lo que haya en esas hojas del Excel se ignora.

La fuente es una configuración (dash_config, clave `fuente_datos`) que cambia Dirección desde el Historial de cargas y se puede regresar en cualquier momento.
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Dict, List, Optional

from app.bitacora import db, overlay, store, validar

log = logging.getLogger("bitacora.fuente")

CLAVE = "fuente_datos"
MOD_AGENTES, MOD_TIPIFS = "agentes_base", "tipificaciones"
HOJAS_OPERACION = ("Agentes", "Tipificaciones", "KPIs Diarios", "Tickets Diarios", "Calidad Interna - Tech Champs", "Calidad Interna - Experts")
COLS_AGENTES = ["No. de Empleado", "Nombre del Agente", "Tipo de Agente", "Horario", "Activo", "Fecha de Alta", "Notas", "Fecha de Baja"]
COLS_TIPIFS = ["Categoría", "Subcategoría (Tipificación de Cierre)", "SLA Esperado", "Estatus Esperado"]


def fuente() -> str:
    if not db.activo():
        return "excel"
    try:
        v = store.config_vigente(CLAVE)
    except Exception:                                                        # noqa: BLE001
        return "excel"
    return "base" if isinstance(v, dict) and v.get("fuente") == "base" else "excel"


def es_base() -> bool:
    return fuente() == "base"


def poner_fuente(valor: str, quien: str) -> None:
    if valor not in ("excel", "base"):
        raise ValueError("fuente debe ser 'excel' o 'base'")
    store.poner_config(CLAVE, {"fuente": valor}, quien)


def historial_fuente() -> List[Dict[str, Any]]:
    try:
        return store.config_historial(CLAVE)
    except Exception:                                                        # noqa: BLE001
        return []


# ------------------------------------------------------------------ catálogos guardados en la base
def _catalogo(modulo: str) -> List[Dict[str, Any]]:
    """Filas vigentes de un catálogo, en el orden en que se migraron (la clave es el número de renglón de la hoja)."""
    return [v["datos"] for v in store.vigentes_por_clave(modulo).values()]


def columnas(modulo: str, por_omision: List[str]) -> List[str]:
    clave = "agentes_columnas" if modulo == MOD_AGENTES else "tipificaciones_columnas"
    v = store.config_vigente(clave)
    return list(v) if isinstance(v, list) and v else list(por_omision)


def catalogo_agentes() -> List[Dict[str, Any]]:
    """Filas de la hoja Agentes guardadas en la base, en el orden en que se migraron: [{encabezado: valor}]."""
    return [d.get("v") or {} for d in _catalogo(MOD_AGENTES)]


def catalogo_tipificaciones() -> List[Dict[str, Any]]:
    return [d.get("v") or {} for d in _catalogo(MOD_TIPIFS)]


def catalogos_base(cap: Optional[Dict[str, Dict[str, Any]]] = None):
    """(agentes{num:{n,t,baja}}, tipificaciones{norm(sub):{sub,catg,sla}}) igual que overlay.catalogos(wb), pero desde la base."""
    agentes: Dict[str, Dict[str, Any]] = {}
    for v in catalogo_agentes():
        num, nom = overlay._num(v.get("No. de Empleado")), v.get("Nombre del Agente")
        if not num or not nom or num in agentes:
            continue
        baja = v.get("Fecha de Baja")
        agentes[num] = {"n": str(nom).strip(), "t": str(v.get("Tipo de Agente") or "").strip(), "baja": dt.date.fromisoformat(baja[:10]) if baja else None}
    tipifs: Dict[str, Dict[str, Any]] = {}
    for v in catalogo_tipificaciones():
        sub = v.get("Subcategoría (Tipificación de Cierre)") or v.get("Subcategoría")
        if sub:
            tipifs.setdefault(validar.norm(sub), {"sub": str(sub).strip(), "catg": v.get("Categoría"), "sla": v.get("SLA Esperado")})
    return agentes, tipifs


# ------------------------------------------------------------------ el libro con la base como fuente
def _fecha_celda(v):
    if isinstance(v, str) and len(v) >= 10 and v[4] == "-" and v[7] == "-":
        try:
            return dt.datetime.strptime(v[:10], "%Y-%m-%d")
        except ValueError:
            return v
    return v


def _reescribir(wb, nombre: str, cols_defecto: List[str], filas) -> None:
    """Deja la hoja con su encabezado y solo las filas dadas (tuplas ya armadas con el mismo orden de columnas)."""
    if nombre in wb.sheetnames:
        ws = wb[nombre]
        if ws.max_row > 1:
            ws.delete_rows(2, ws.max_row)
    else:
        ws = wb.create_sheet(nombre)
        ws.append(cols_defecto)
    for f in filas:
        ws.append(list(f))


def _reescribir_catalogo(wb, nombre: str, cols_config: List[str], filas: List[Dict[str, Any]]) -> None:
    """Agentes / Tipificaciones: se conserva el orden de columnas que ya trae la hoja (el pipeline las busca por nombre) y se agregan las que falten."""
    cols = list(cols_config)
    if nombre in wb.sheetnames:
        head = [c.value for c in wb[nombre][1] if c.value]
        cols = head + [c for c in cols_config if c not in head]
        ws = wb[nombre]
        ws.delete_rows(1, ws.max_row)
    else:
        ws = wb.create_sheet(nombre)
    ws.append(cols)
    for v in filas:
        ws.append([_fecha_celda(v.get(c)) if c.startswith("Fecha") else v.get(c) for c in cols])


def a_base(wb, cap: Optional[Dict[str, Dict[str, Any]]] = None) -> None:
    """Sustituye en `wb` (en memoria) las hojas de operación por lo guardado en la base. Las hojas administrativas no se tocan."""
    cap = overlay.capa() if cap is None else cap
    _reescribir_catalogo(wb, "Agentes", columnas(MOD_AGENTES, COLS_AGENTES), catalogo_agentes())
    _reescribir_catalogo(wb, "Tipificaciones", columnas(MOD_TIPIFS, COLS_TIPIFS), catalogo_tipificaciones())
    # operación
    def hoja(nombre, defecto):
        if nombre in wb.sheetnames:
            ws = wb[nombre]
            head = [c.value for c in ws[1]]
        else:
            head = defecto
        return head, {h: i for i, h in enumerate(head)}

    kh, kix = hoja("KPIs Diarios", ["Fecha", "Nombre del Agente", "Tipo de Agente (auto)", "Calidad (%)", "CSAT (%)", "1ª Respuesta (seg)", "Respuesta Final (min)", "Notas"])
    _reescribir(wb, "KPIs Diarios", kh, [overlay.fila_kpi(kh, kix, d) for d in sorted(cap.get("kpis", {}).values(), key=lambda d: (d["fecha"], str(d["emp"])))])
    th, tix = hoja("Tickets Diarios", ["ID de Ticket", "Fecha de Llegada del Ticket", "Hora de Llegada del Ticket", "Fecha de Recepción", "Hora de Recepción", "Folio de Ticket (Conekta)",
                                       "Nombre del Agente", "Tipo de Agente (auto)", "Subcategoría de Cierre", "Categoría (auto)", "SLA Esperado (auto)", "Estatus del Ticket",
                                       "Fecha de Cierre", "Hora de Cierre", "Notas"])
    _reescribir(wb, "Tickets Diarios", th, [overlay.fila_ticket(th, tix, d) for d in sorted(cap.get("tickets", {}).values(), key=lambda d: (d["fecha"], d.get("hora") or "", int(d["folio"])))])
    for part, nombre, crit in (("caltc", "Calidad Interna - Tech Champs", overlay.CAL_TECH_HEAD), ("calex", "Calidad Interna - Experts", overlay.CAL_EXPERTS_HEAD)):
        ch, cix = hoja(nombre, ["Fecha", "Nombre del Agente", "Tipo de Agente (auto)", "ID de Ticket"] + crit + ["Puntaje Ponderado (%)", "Nombre del Evaluador", "Notas"])
        sel = sorted((d for d in cap.get("calidad", {}).values() if d["part"] == part), key=lambda d: (d["fecha"], str(d["emp"]), str(d["tk"])))
        _reescribir(wb, nombre, ch, [overlay.fila_calidad(ch, cix, d, crit) for d in sel])


def cargar_libro(path: str, base: Optional[bool] = None, cap: Optional[Dict[str, Dict[str, Any]]] = None):
    """openpyxl.load_workbook(path, data_only=True) y, si la fuente es la base (o se pide con base=True), con las hojas de operación armadas desde la base."""
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    if (es_base() if base is None else base):
        a_base(wb, cap)
    return wb
