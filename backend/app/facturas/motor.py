"""Trazabilidad de facturas para Mesa de Facturación / Mesa de control (prototipo 18.30, Ingersoll Rand).

Cada factura es rastreable en cada uno de sus movimientos:
  · El supervisor carga el lote del día (CSV o Excel bajado de EDX). Toda factura nueva «nace» en «Sin acción» a la hora de la carga: ese reloj es el tiempo real de respuesta.
  · El ejecutivo (agente) pega la factura, ve su historial y cuánto lleva en su última fase, y le da una nueva tipificación con comentarios.
  · Solo «Factura enviada», «Factura enviada Portal», «Fac aceptada en proceso de pago» (con y sin portal), «Pagado», «OK», «OK refacturado» y «Factura de venta» cierran la factura; todo lo demás sigue pendiente hasta que alguien la cierre y puede volver a moverse
    (una cerrada puede reabrirse: se queda en el historial y el reloj vuelve a correr).
  · El tiempo es corrido (viernes a lunes cuenta completo). La bitácora sale en el formato del Concentrado, con una columna de tiempo por fase.

Prototipo: JSON bajo el directorio de datos de Asistencia (facturas/<slug>.json): {facturas: {doc: {...}}, movs: [...], lotes: [...], config: {...}}.
"""
from __future__ import annotations

import csv
import difflib
import datetime as dt
import io
import json
import os
import re
import threading
import unicodedata
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from app.asistencia import store as astore

MESES_TXT = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

_LOCK = threading.Lock()

# (nombre, cierra, dueño). El dueño sale de la hoja «Auxiliares» de la bitácora; lo que no venía ahí queda en Mesa de control.
CATALOGO: List[Tuple[str, bool, str]] = [
    ("Sin acción", False, "Mesa de control"),
    ("Factura enviada", True, "Mesa de control"),
    ("Factura enviada Portal", True, "Mesa de control"),
    ("Pagado", True, "Mesa de control"),
    ("Fac aceptada en proceso de pago", True, "Mesa de control"),
    ("Fac aceptada en proceso de pago (portal)", True, "Mesa de control"),
    ("Enviadas sin aceptación", False, "Mesa de control"),
    ("Sin acuse de entrega (Logística)", False, "Mesa de control"),
    ("Sin entrada / por ingresar a portal", False, "Mesa de control"),
    ("Sin acceso al portal", False, "Mesa de control"),
    ("Pendiente firma del cliente", False, "Mesa de control"),
    ("Pendiente revisión física (MC)", False, "Mesa de control"),
    ("No timbrado", False, "Mesa de control"),
    ("Formato refactura pendiente", False, "Mesa de control"),
    ("Factura rechazada portal", False, "Mesa de control"),
    ("Pendiente enviar a aprobación", False, "Ejecutivo y Mesa de control"),
    ("Pendiente autorización para refactura", False, "Ejecutivo y Mesa de control"),
    ("Pendiente emisión de re-fac y/o cancelación (Diana/OM)", False, "Ejecutivo y Mesa de control"),
    ("Generar nueva OC", False, "Ejecutivo y Mesa de control"),
    ("Serv por realizar (fac sin reporte)", False, "Ejecutivo y Mesa de control"),
    ("Soportes pendientes (evidencia fotográfica, formatos adic)", False, "Ejecutivo y Mesa de control"),
    ("Void", False, "Ejecutivo y Mesa de control"),
    ("Proceso devolución material", False, "Ejecutivo y Mesa de control"),
    ("OK refacturado", True, "Ejecutivo y Mesa de control"),
    ("Factura de venta", True, "Ejecutivo y Mesa de control"),
    ("Pago último día de mes (excepciones)", False, "Mesa de control"),
    ("No aplicado / no asociado al cierre de mes", False, "Mesa de control"),
    ("Ejecutivo crédito", False, "Ejecutivo de crédito"),
    ("Dispute", False, "Ejecutivo y Mesa de control"),
    ("Dispute resuelta", False, "Ejecutivo y Mesa de control"),
    ("Legal", False, "Mesa de control"),
    ("Nota de crédito", False, "Mesa de control"),
    ("Asociado", False, "Mesa de control"),
    ("OK", True, "Mesa de control"),
    ("Inmerecidos", False, "Mesa de control"),
    ("Order Management", False, "Mesa de control"),
    ("Ventas", False, "Vendedor"),
    ("Pago bloqueado - complemento pendiente", False, "Mesa de control"),
    ("Pendiente autorización cancelación / ajuste / desasoc", False, "Mesa de control"),
    ("WO", False, "Mesa de control"),
    ("Saldos a favor", False, "Mesa de control"),
    ("Proceso devolución de dinero", False, "Mesa de control"),
    ("Cartas enviadas", False, "Mesa de control"),
    ("El cliente ya cerró su año", False, "Mesa de control"),
    ("Desasoc - ajuste - pendiente OTC cash (Betza)", False, "Mesa de control"),
    ("REPSE - OTC cash (Betza)", False, "Mesa de control"),
    ("Pemex", False, "Mesa de control"),
    ("No envía mesa de control", False, "Mesa de control"),
    ("No envía ejecutivo de crédito", False, "Ejecutivo de crédito"),
    ("No envía vendedor", False, "Vendedor"),
]
_POR_NOMBRE = {n: (c, d) for n, c, d in CATALOGO}
MEDIOS = ["Correo", "Teams", "Llamada", "WhatsApp"]
INICIAL = "Sin acción"


def catalogo(para_elegir: bool = False) -> List[Dict[str, Any]]:
    """Con para_elegir=True sale sin «Sin acción», con las que cierran la factura primero y cada grupo en orden alfabético: así nacen las facturas, pero ninguna puede volver a ese estado."""
    lista = [{"nombre": n, "cierra": c, "dueno": d} for n, c, d in CATALOGO if not (para_elegir and n == INICIAL)]
    return sorted(lista, key=lambda x: (not x["cierra"], _sin_acentos(x["nombre"]))) if para_elegir else lista     # primero las que cierran, luego el resto; cada grupo A-Z


def comentario_valido(t: str) -> bool:
    """Un comentario real: trae al menos 3 letras. Solo números, puntos o signos no cuentan."""
    letras = [ch for ch in str(t or "") if ch.isalpha()]
    return len(letras) >= 3


# Intercos (reglas de Jan, 19.0.8): al ejecutivo solo le salen estas tipificaciones (además de «Sin acción», con la que nace la factura).
# «Factura enviada» = ya se envió, proceso cerrado. «No envía mesa de control» = tienen una escala (Iscala) que no se envía: se cierra con esa categoría.
# «Pendiente emisión de re-fac y/o cancelación (Diana/OM)» = se canceló la factura: sigue abierta. «Sin acción» = aún no se envía.
INTERCOS_CIERRAN = ("Factura enviada", "No envía mesa de control")
INTERCOS_OPCIONES = ("Factura enviada", "No envía mesa de control", "Pendiente emisión de re-fac y/o cancelación (Diana/OM)")


# Complementos (19.0.9): al ejecutivo solo le salen estas cuatro (además de «Sin acción», con la que nace lo que se carga sin estatus). Solo «Complemento enviado» cierra.
COMPLEMENTOS_CIERRAN = ("Complemento enviado",)
COMPLEMENTOS_OPCIONES = ("Complemento enviado", "Complemento sin ID / entrada", "Error en complemento", "Error en portal")
_POR_NOMBRE.update({n: (n in COMPLEMENTOS_CIERRAN, "Mesa de control") for n in COMPLEMENTOS_OPCIONES})      # existen para registrarse, pero no se ofrecen en el catálogo de Facturas
_RESTRINGIDOS = {"Intercos": (INTERCOS_OPCIONES, INTERCOS_CIERRAN), "Complementos": (COMPLEMENTOS_OPCIONES, COMPLEMENTOS_CIERRAN)}


def cierra(est: str, proc: str = "") -> bool:
    r = _RESTRINGIDOS.get(proc)
    if r and est in r[0] + (INICIAL,):
        return est in r[1]
    return bool(_POR_NOMBRE.get(est, (False, ""))[0])


def opciones_de(proc: str = "") -> Optional[List[Dict[str, Any]]]:
    """Las tipificaciones que se ofrecen para una factura de ese proceso (None = el catálogo completo). Primero las que cierran."""
    r = _RESTRINGIDOS.get(proc)
    if not r:
        return None
    return [{"nombre": n, "cierra": cierra(n, proc), "dueno": dueno(n)} for n in sorted(r[0], key=lambda n: (not cierra(n, proc), _sin_acentos(n)))]


def dueno(est: str) -> str:
    return _POR_NOMBRE.get(est, (False, "Mesa de control"))[1]


# ------------------------------------------------------------------ almacén
def _dir() -> str:
    d = os.path.join(astore.data_dir(), "facturas")
    os.makedirs(d, exist_ok=True)
    return d


def _ruta(slug: str) -> str:
    return os.path.join(_dir(), re.sub(r"[^a-z0-9_]", "", slug.lower()) + ".json")


def _cargar(slug: str) -> Dict[str, Any]:
    try:
        with open(_ruta(slug), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d.setdefault("facturas", {})
    d.setdefault("movs", [])
    d.setdefault("lotes", [])
    d.setdefault("config", {"activo": False, "asignacion": {}})
    return d


def _guardar(slug: str, d: Dict[str, Any]) -> None:
    ruta = _ruta(slug)
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, ruta)


def _para_archivo(t: str) -> str:
    """Texto seguro para el nombre de un archivo, sin acentos («Facturación» -> «Facturacion»)."""
    base = "".join(ch for ch in unicodedata.normalize("NFD", str(t or "")) if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^A-Za-z0-9_-]+", "_", base).strip("_")


def _sin_acentos(t: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", str(t or "")) if unicodedata.category(ch) != "Mn").lower().strip()


def activo(slug: str, nombre: str = "") -> bool:
    """Se enciende solo en campañas de facturación (por el nombre) o cuando quien crea campañas lo activa."""
    d = _cargar(slug)
    if d["config"].get("activo"):
        return True
    return "factur" in _sin_acentos(nombre) or "mesa de control" in _sin_acentos(nombre)


def es_mesa_ir(nombre: str) -> bool:
    """Solo IR · Mesa de Control / Mesa de Facturación: ahí todos ven todo y Janet trabaja como un ejecutivo. Las demás campañas con facturas siguen como siempre."""
    n = _sin_acentos(nombre)
    return "mesa de facturacion" in n or "mesa de control" in n or "ingersoll" in n


def config(slug: str) -> Dict[str, Any]:
    return _cargar(slug)["config"]


def fijar_config(slug: str, activo_: Optional[bool], asignacion: Optional[Dict[str, List[str]]]) -> Dict[str, Any]:
    with _LOCK:
        d = _cargar(slug)
        if activo_ is not None:
            d["config"]["activo"] = bool(activo_)
        if asignacion is not None:
            d["config"]["asignacion"] = {str(z).strip().upper(): [str(e).strip() for e in v if str(e).strip()] for z, v in asignacion.items() if str(z).strip()}
        _guardar(slug, d)
        return d["config"]


ZONA_EJECUTIVO_DEFECTO = {"DF": "mario", "MY": "edith", "MI": "gabriela"}              # quien atiende cada zona mientras el supervisor no reparta otra cosa


def _por_defecto(slug: str) -> Dict[str, List[str]]:
    """{zona: [No. de empleado]} de los ejecutivos de siempre (Mario en DF, Edith en MY, Gabriela en MI) buscados por su primer nombre en el equipo de la campaña."""
    try:
        from app.campanas import store as cstore
        gente = [(str(p.get("emp") or ""), _clave(p.get("nom") or p.get("dn") or "").split(" ")[:1]) for p in cstore.agentes_de(slug) if p.get("emp")]
    except Exception:                                                                              # noqa: BLE001
        return {}
    out: Dict[str, List[str]] = {}
    for z, pila in ZONA_EJECUTIVO_DEFECTO.items():
        emp = [e for e, pn in gente if pn == [pila]]
        if len(emp) == 1:
            out[z] = emp
    return out


def asignacion_efectiva(slug: str, d: Dict[str, Any]) -> Dict[str, List[str]]:
    """El reparto que fijó el supervisor y, en las zonas donde no fijó ninguno, el de siempre."""
    asig = {z: list(v) for z, v in (d["config"].get("asignacion") or {}).items() if v}
    for z, v in _por_defecto(slug).items():
        asig.setdefault(z, v)
    return asig


def reasignar(slug: str) -> int:
    """Facturas sin ejecutivo, o con uno que no atiende su zona y que nadie ha trabajado todavía, pasan al de su zona. Devuelve cuántas cambiaron."""
    with _LOCK:
        d = _cargar(slug)
        asig = asignacion_efectiva(slug, d)
        tocadas = {m["doc"] for m in d["movs"] if not m.get("auto")}
        rr: Dict[str, int] = defaultdict(int)
        n = 0
        for doc in sorted(d["facturas"]):
            f = d["facturas"][doc]
            ags = asig.get(f["zona"]) or []
            if (f.get("proc") or "Facturas") != "Facturas" or not ags or f.get("ag") in ags or (f.get("ag") and doc in tocadas):
                continue
            f["ag"] = ags[rr[f["zona"]] % len(ags)]
            rr[f["zona"]] += 1
            n += 1
        if n:
            _guardar(slug, d)
        return n


ZONAS_BASE = ("DF", "MY", "MI")                                     # las zonas de siempre
PROCESOS = ("Facturas", "Intercos", "Complementos")                 # Facturas es lo de siempre; Intercos y Complementos llevan su propio layout y su «Quién lo trabajó»
PROCESOS_CON_LAYOUT = ("Intercos", "Complementos")
HOJA_DEL_PROCESO = {"Intercos": "intercos", "Complementos": "base"}      # hoja del Excel que se lee cuando el libro trae varias


def proceso_valido(texto: str) -> str:
    """El proceso del catálogo que corresponde a lo escrito («intercos» → «Intercos»); vacío o desconocido es «Facturas»."""
    k = _clave(texto)
    return next((p for p in PROCESOS if _clave(p) == k), "Facturas")


SUPERVISORA = "Janet Lara Cora"                                     # la supervisora de Mesa de Facturación, con su nombre completo del layout de supervisores
_ES_SUPERVISORA = ("janet", "janet lara", "janet lara cora", "lara cora janet", "lara janet")


def nombres_trabajan(equipo: Optional[List[str]] = None) -> List[str]:
    """Lista de «Quién lo trabajó» de la plantilla: la supervisora y el equipo, todos con nombre completo."""
    return [SUPERVISORA] + [n for n in (equipo or []) if n and _clave(n) not in _ES_SUPERVISORA]


def zonas_de(slug: str, emp: str) -> List[str]:
    a = _cargar(slug)["config"].get("asignacion") or {}
    return sorted(z for z, v in a.items() if str(emp) in v)


# ------------------------------------------------------------------ tiempo
def _t(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s)


def texto_duracion(seg: Optional[float]) -> str:
    if seg is None:
        return ""
    m = int(max(0, seg) // 60)
    d, r = divmod(m, 1440)
    h, mi = divmod(r, 60)
    if d:
        return f"{d} d {h} h" if h else f"{d} d"
    if h:
        return f"{h} h {mi} min" if mi else f"{h} h"
    return f"{mi} min"


# ------------------------------------------------------------------ lectura del lote (CSV o Excel de EDX)
_ALIAS = {
    "doc": ["document", "documento", "factura", "folio factura", "no factura", "invoice", "doc"],
    "cliente": ["cust_name", "cust name", "custumer", "cliente", "customer name", "nombre cliente", "customer"],   # en el tracker «Customer» es el número y «Custumer» el nombre
    "folio": ["folio iscala", "folio"],
    "moneda": ["currency", "moneda"],
    "po": ["po", "orden de compra", "oc"],
    "categoria": ["categoria", "category"],
    "vendedor": ["vendedor", "salesperson", "sales rep"],
    "zona": ["zona", "zone", "region", "región"],
    "estatus": ["comentarios", "estatus", "status", "estado"],                                         # en el tracker de Mesa de control es el último estatus de la factura
    "nota": ["comentarios mesa de control", "comentarios mc"],
    "quien": ["quien lo trabajo", "trabajado por", "trabajo", "ejecutivo", "responsable"],           # quién gestionó la factura: un ejecutivo del equipo o Janet
}


def _clave(t: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _sin_acentos(t)).strip()


_ALIAS_PROCESO = {
    "Intercos": {"estatus": ["status resguardo contabilidad", "status resguardo", "estatus", "status"], "nota": ["comentarios mesa de control", "comentarios mc"]},
    "Complementos": {"doc": ["numero", "no complemento", "complemento", "documento"], "cliente": ["nombre receptor", "nombre del receptor", "receptor", "cliente"],
                     "estatus": ["status", "estatus"], "nota": ["comentarios"], "ayuda": ["mesa de ayuda"], "serie": ["serie"]},
}
_CORREO_PORTAL = {"complemento enviado": "Complemento enviado", "enviado": "Complemento enviado", "enviado por correo": "Complemento enviado", "correo": "Complemento enviado", "correo y portal": "Complemento enviado",
                  "portal y correo": "Complemento enviado", "subido a portal": "Complemento enviado", "portal": "Complemento enviado",
                  "complemento sin id entrada": "Complemento sin ID / entrada", "sin id entrada": "Complemento sin ID / entrada", "sin id": "Complemento sin ID / entrada",
                  "error en complemento": "Error en complemento", "error complemento": "Error en complemento", "error en portal": "Error en portal", "error portal": "Error en portal"}      # lo que se anota en Complementos, llevado a sus cuatro estatus (19.0.9)
_APODOS = {"gaby": "gabriela", "jan": "janet"}


def estatus_del_catalogo(texto: str) -> str:
    """Lleva lo que escribió Janet («Sin Acuse de entrega (Logistica)», «Inmereciedos») al nombre exacto del catálogo; vacío si no se reconoce."""
    k = _clave(texto)
    if not k:
        return ""
    claves = {_clave(n): n for n, _c, _d in CATALOGO}
    if k in claves:
        return claves[k]
    cerca = difflib.get_close_matches(k, list(claves), n=1, cutoff=0.82)                                 # tolera erratas («marterial», «pendietes»)
    return claves[cerca[0]] if cerca else ""


def _mapa(cabecera: List[Any], proceso: str = "Facturas") -> Dict[str, int]:
    h = [_clave(x) for x in cabecera]
    alias_todos = dict(_ALIAS)
    alias_todos.update(_ALIAS_PROCESO.get(proceso, {}))
    out: Dict[str, int] = {}
    for campo, alias in alias_todos.items():
        for a in alias:
            if _clave(a) in h:
                out[campo] = h.index(_clave(a))
                break
    return out


def leer_lote(contenido: bytes, nombre: str, proceso: str = "Facturas") -> Tuple[List[Dict[str, str]], List[str]]:
    """Devuelve (filas, avisos). Acepta .csv y .xlsx/.xlsm; busca la fila de encabezados en las primeras 15."""
    filas_brutas: List[List[Any]] = []
    n = (nombre or "").lower()
    if n.endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        mejor: List[List[Any]] = []
        propia = HOJA_DEL_PROCESO.get(proceso)
        for ws in wb.worksheets:                                                                        # el tracker trae varias hojas: la del proceso por su nombre y, si no, la que tiene la columna de la factura y más filas
            hoja = [list(r) for r in ws.iter_rows(values_only=True)]
            if propia and _clave(ws.title) == propia and any("doc" in _mapa(r, proceso) for r in hoja[:15]):
                mejor = hoja
                break
            if any("doc" in _mapa(r, proceso) for r in hoja[:15]) and len(hoja) > len(mejor):
                mejor = hoja
        filas_brutas = mejor or [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    else:
        txt = contenido.decode("utf-8-sig", errors="replace")
        try:
            dialecto = csv.Sniffer().sniff(txt[:4000], delimiters=",;\t|")
        except csv.Error:
            dialecto = csv.excel
        filas_brutas = [list(r) for r in csv.reader(io.StringIO(txt), dialecto)]
    avisos: List[str] = []
    cab_i, mapa = None, {}
    for i, r in enumerate(filas_brutas[:15]):
        m = _mapa(r, proceso)
        if "doc" in m:
            cab_i, mapa = i, m
            break
    if cab_i is None:
        raise ValueError("No encontré la columna de la factura. El archivo necesita una columna llamada Document, Documento o Factura.")
    faltan = [c for c in ("cliente", "folio", "moneda", "po", "categoria", "vendedor") if c not in mapa]
    if faltan and proceso != "Complementos":
        avisos.append("No venían estas columnas y quedan vacías: " + ", ".join(faltan) + ".")
    filas: List[Dict[str, str]] = []
    sin_reconocer: Dict[str, int] = defaultdict(int)
    for r in filas_brutas[cab_i + 1:]:
        def g(c: str) -> str:
            i = mapa.get(c)
            v = r[i] if i is not None and i < len(r) else None
            if isinstance(v, float) and v.is_integer():                                              # Excel entrega 12345 como 12345.0
                v = int(v)
            return "" if v is None else str(v).strip()
        doc = g("doc")
        if not doc:
            continue
        if proceso == "Complementos" and g("serie") and not doc.upper().startswith(g("serie").upper()):
            doc = f"{g('serie').upper()}-{doc}"                                                     # el complemento se identifica por serie y número («RR-28847»)
        crudo = g("estatus")
        nota = g("nota")
        if proceso == "Complementos":
            est = _CORREO_PORTAL.get(_clave(crudo), "")
            if not est and _clave(g("ayuda")) == "ok":
                est = "Complemento enviado"                                                         # «OK» de la Mesa de ayuda sin otro estatus: cuenta como resuelto
            if est and crudo and _clave(crudo) != _clave(est):
                nota = (f"Complemento: {crudo}." + (f" {nota}" if nota else "")).strip()
            if crudo and not est and _clave(crudo) not in ("pendiente",):
                sin_reconocer[crudo] += 1
        else:
            est = estatus_del_catalogo(crudo)
            if crudo and not est:
                sin_reconocer[crudo] += 1
        zona = g("zona").upper()
        if not zona and proceso == "Intercos":
            pre = re.match(r"([A-Za-z]{2})[-\s]?\d", doc)
            zona = pre.group(1).upper() if pre and pre.group(1).upper() in ZONAS_BASE else ""      # en Intercos la zona sale del prefijo de la factura (DF-, MY-, MI-)
        filas.append({"doc": doc, "cliente": g("cliente"), "folio": g("folio"), "moneda": g("moneda"), "po": g("po"), "categoria": g("categoria"),
                      "vendedor": g("vendedor"), "zona": zona, "estatus": est, "nota": nota, "quien": g("quien")})
    if proceso in PROCESOS_CON_LAYOUT and "quien" not in mapa:
        avisos.append("El archivo no trae la columna «Quién lo trabajó»: las piezas entran sin responsable y no suman a nadie en Producción. Agrégala al final con Gaby, Mario, Edith o Janet.")
    if "estatus" in mapa:
        n_est = sum(1 for f in filas if f["estatus"])
        avisos.append(f"Estatus de la columna «{filas_brutas[cab_i][mapa['estatus']]}»: {n_est} de {len(filas)} facturas traen un estatus reconocido; las demás entran en «Sin acción».")
        if sin_reconocer:
            avisos.append("Estatus que no están en el catálogo (entran en «Sin acción»): " + ", ".join(f"{k} ({v})" for k, v in sorted(sin_reconocer.items(), key=lambda x: -x[1])[:8]) + ".")
    return filas, avisos


PLANTILLA_COLUMNAS = ["Customer", "Custumer", "Document", "Doc_Date", "Due_Date", "Folio Iscala ", "currency", "doctype", "Orig_Balance", "USD", "PO", "Office", "Planta",
                      "Comentarios", "Quién lo trabajó", "VENDEDOR", "Fecha Acuse", "COMENTARIOS MESA DE CONTROL", "Fecha Solicitud Revision Fisica", "Fecha de ingreso", "Comment Invoice"]


COLUMNAS_PROCESO = {
    "Intercos": ["Customer", "Cust_Name", "Document", "Doc_Date", "Due_Date", "Folio Iscala ", "currency", "doctype", "Orig_Balance", "USD", "PO", "Office", "Categoria",
                 "Status Resguardo / Contabilidad", "VENDEDOR", "Fecha Acuse", "COMENTARIOS MESA DE CONTROL", "Fecha de servicio realizado", "Fecha de ingreso", "fecha refact", "Quién lo trabajó"],
    "Complementos": ["IdDocument", "Tipo Documento", "UUID", "Serie", "Número", "Fecha", "RFC Receptor", "Nombre Receptor", "Moneda", "Valor Total", "Status ", "Comentarios",
                     "MESA DE AYUDA", "Quién lo trabajó"],
}
HOJA_PLANTILLA = {"Intercos": "Intercos", "Complementos": "Base"}
ESTATUS_COMPLEMENTOS = list(COMPLEMENTOS_OPCIONES)


def plantilla_proceso(proceso: str, equipo: Optional[List[str]] = None) -> Tuple[bytes, str]:
    """Plantilla de Intercos o de Complementos: las columnas de su Excel de trabajo y, al final, «Quién lo trabajó» (Gaby, Mario, Edith o Janet) con lista desplegable."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    cols = COLUMNAS_PROCESO[proceso]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = HOJA_PLANTILLA[proceso]
    ws.append(cols)
    obligatorias = ("Document", "Número", "Quién lo trabajó")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="E8590C" if c.value in obligatorias else "44546A")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for i, c in enumerate(cols, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 38 if "COMENTARIOS" in str(c).upper() else 20
    ws.freeze_panes = "A2"
    nombres = nombres_trabajan(equipo)
    eq = wb.create_sheet("Equipo")
    eq.append(["Quién lo trabajó"])
    eq["A1"].font = Font(bold=True)
    for n in nombres:
        eq.append([n])
    eq.column_dimensions["A"].width = 36
    colq = openpyxl.utils.get_column_letter(cols.index("Quién lo trabajó") + 1)
    dq = DataValidation(type="list", formula1=f"=Equipo!$A$2:$A${len(nombres) + 1}", allow_blank=True, showErrorMessage=False)
    ws.add_data_validation(dq)
    dq.add(f"{colq}2:{colq}8000")
    cat = wb.create_sheet("Estatus")
    cat.append(["Estatus", "Resuelve"])
    cat["A1"].font = Font(bold=True)
    cat["B1"].font = Font(bold=True)
    if proceso == "Complementos":
        lista = [(n, "Sí" if n in COMPLEMENTOS_CIERRAN else "No") for n in ESTATUS_COMPLEMENTOS]
        colst = "Status "
    else:
        lista = [(n, "Sí" if cierra(n, "Intercos") else "No") for n in sorted(INTERCOS_OPCIONES, key=lambda n: (not cierra(n, "Intercos"), _sin_acentos(n)))]      # Intercos: solo las tipificaciones de Jan
        colst = "Status Resguardo / Contabilidad"
    for n, r in lista:
        cat.append([n, r])
    cat.column_dimensions["A"].width = 56
    colS = openpyxl.utils.get_column_letter(cols.index(colst) + 1)
    ds = DataValidation(type="list", formula1=f"=Estatus!$A$2:$A${len(lista) + 1}", allow_blank=True, showErrorMessage=False)
    ws.add_data_validation(ds)
    ds.add(f"{colS}2:{colS}8000")
    ayuda = wb.create_sheet("Cómo llenarla", 0)
    pasos = [f"Plantilla de carga · proceso {proceso}", "",
             f"1. Pega tu Excel de {proceso} en la hoja «{HOJA_PLANTILLA[proceso]}», debajo de los encabezados y en ese mismo orden. Si subes tu libro completo se lee la hoja «{HOJA_PLANTILLA[proceso]}».",
             "2. La última columna, «Quién lo trabajó» (naranja), dice quién lo hace: Gaby, Mario, Edith o Janet. Con eso cada pieza viaja al perfil de esa persona y a Producción.",
             (f"3. «{colst.strip()}» es el estatus. Lo que no traiga estatus de los que resuelven queda pendiente. Opciones: Complemento enviado (resuelve), Complemento sin ID / entrada, Error en complemento y Error en portal; también cuenta el «OK» de la Mesa de ayuda como enviado."
              if proceso == "Complementos" else
              f"3. «{colst}» es el estatus (lista desplegable). Opciones: Factura enviada y No envía mesa de control (resuelven) y Pendiente emisión de re-fac y/o cancelación (Diana/OM). Lo que no traiga estatus queda en Sin acción."),
             "4. Una pieza que ya estaba no se duplica: si cambió su estatus o quién la trabaja, vale lo último que subes.",
             "5. Sube el archivo desde Historial de cargas, en la tarjeta del proceso."]
    for linea in pasos:
        ayuda.append([linea])
    ayuda["A1"].font = Font(bold=True, size=14)
    ayuda.column_dimensions["A"].width = 150
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue(), f"Plantilla_{proceso}.xlsx"


def plantilla_xlsx(zona: str = "", equipo: Optional[List[str]] = None, proceso: str = "Facturas") -> Tuple[bytes, str]:
    """Plantilla de carga: las mismas columnas del tracker de Mesa de control. «Comentarios» es el estatus y trae lista desplegable con el catálogo."""
    proceso = proceso_valido(proceso)
    if proceso in PROCESOS_CON_LAYOUT:
        return plantilla_proceso(proceso, equipo)
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    zona = (zona or "").strip().upper()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Facturas"
    ws.append(PLANTILLA_COLUMNAS)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="E8590C" if c.value in ("Document", "Comentarios") else "44546A")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for i, c in enumerate(PLANTILLA_COLUMNAS, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 38 if c.startswith("COMENTARIOS") or c == "Comment Invoice" else 20
    ws.freeze_panes = "A2"
    cat = wb.create_sheet("Catálogo de estatus")
    cat.append(["Estatus", "Espera a", "Cierra la factura"])
    for c in cat[1]:
        c.font = Font(bold=True)
    for n, cierra_, due in CATALOGO:
        cat.append([n, due, "Sí" if cierra_ else "No"])
    cat.column_dimensions["A"].width = 62
    cat.column_dimensions["B"].width = 30
    cat.column_dimensions["C"].width = 18
    col = openpyxl.utils.get_column_letter(PLANTILLA_COLUMNAS.index("Comentarios") + 1)
    dv = DataValidation(type="list", formula1=f"='Catálogo de estatus'!$A$2:$A${len(CATALOGO) + 1}", allow_blank=True, showErrorMessage=False)
    ws.add_data_validation(dv)
    dv.add(f"{col}2:{col}5000")
    nombres = nombres_trabajan(equipo)
    eq = wb.create_sheet("Equipo")
    eq.append(["Quién lo trabajó"])
    eq["A1"].font = Font(bold=True)
    for n in nombres:
        eq.append([n])
    eq.column_dimensions["A"].width = 36
    colq = openpyxl.utils.get_column_letter(PLANTILLA_COLUMNAS.index("Quién lo trabajó") + 1)
    dq = DataValidation(type="list", formula1=f"=Equipo!$A$2:$A${len(nombres) + 1}", allow_blank=True, showErrorMessage=False)
    ws.add_data_validation(dq)
    dq.add(f"{colq}2:{colq}5000")
    ayuda = wb.create_sheet("Cómo llenarla", 0)
    for linea in ["Plantilla de carga de facturas" + (f" · zona {zona}" if zona else ""),
                  "",
                  "1. Pega el tracker en la hoja «Facturas», debajo de los encabezados (puedes pegar todas las columnas del tracker en ese mismo orden).",
                  "2. Solo es obligatoria «Document» (naranja). «Comentarios» es el estatus actual de la factura: elígelo de la lista o pégalo tal como lo traías.",
                  "3. Lo que no esté en «Factura enviada», «Factura enviada Portal» o «Pagado» queda como pendiente con ese estatus.",
                  "4. Una factura sin estatus entra como «Sin acción». Un estatus que no esté en el catálogo también, y la carga te avisa cuál fue.",
                  "5. «Quién lo trabajó»: el ejecutivo que la gestionó (Mario, Edith, Gaby…) o Janet Lara Cora. Escríbelo con nombre completo. Va junto al estatus.",
                  "6. El rastreo empieza el día de la carga: lo anterior no se reconstruye. Una factura que ya estaba no se duplica; si su estatus cambió en tu tracker, lo último que subes es lo que vale y se agrega como movimiento nuevo.",
                  "7. Sube el archivo desde Historial de cargas, en la tarjeta de la zona que corresponde. Cada zona lleva su propio tracker."]:
        ayuda.append([linea])
    ayuda["A1"].font = Font(bold=True, size=14)
    ayuda.column_dimensions["A"].width = 140
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue(), f"Plantilla_facturas{'_' + zona if zona else ''}.xlsx"


# ------------------------------------------------------------------ lote
def _quien(texto: str, equipo: Dict[str, str]) -> Tuple[str, str]:
    """(número de empleado, nombre) de quien trabajó la factura. «Mario» o «Mario Pérez» → el ejecutivo; «Gaby» → Gabriela; Janet sin número en el equipo o desconocido → ("", lo escrito o el tracker)."""
    k = _clave(texto)
    if k:
        t = k.split(" ")
        k = " ".join([_APODOS.get(t[0], t[0])] + t[1:])
        for emp, nom in equipo.items():
            kn = _clave(nom)
            if kn and (k == kn or kn.startswith(k + " ") or k.startswith(kn + " ")):
                return emp, nom
        if k in _ES_SUPERVISORA:
            return "", SUPERVISORA
    return "", (texto or "").strip() or "Tracker de Mesa de control"


def cargar_lote(slug: str, filas: List[Dict[str, str]], archivo: str, autor: str, zona_defecto: str, ahora: dt.datetime, fecha_lote: str = "",
                equipo: Optional[Dict[str, str]] = None, modo: str = "diaria", proceso: str = "Facturas") -> Dict[str, Any]:
    """modo «diaria» (Historial de cargas): toda factura nueva nace «Sin acción», venga el estatus que venga. modo «tracker» (Historial de cargas): la nueva entra con el estatus del tracker
    y lo que no esté enviado o pagado queda pendiente. En los dos, una factura que ya estaba y trae un estatus distinto toma el último.
    Lo último que sube la supervisora es la verdad: una factura que ya estaba y trae un estatus distinto recibe un movimiento nuevo con ese estatus, a nombre de quien lo trabajó.
    fecha_lote (AAAA-MM-DD, por defecto hoy) es el día al que pertenece el lote: de ahí sale el mes en Producción. El reloj de respuesta cuenta desde la hora real de la carga."""
    proceso = proceso_valido(proceso)
    if proceso != "Facturas":
        modo, zona_defecto = "tracker", ""                                       # Intercos y Complementos traen su estatus y quién los trabajó en el propio layout
    zona_defecto = (zona_defecto or "").strip().upper()
    fecha_lote = (fecha_lote or ahora.date().isoformat())[:10]
    with _LOCK:
        d = _cargar(slug)
        lid = (max([x["id"] for x in d["lotes"]]) if d["lotes"] else 0) + 1
        asign = asignacion_efectiva(slug, d)
        rr: Dict[str, int] = defaultdict(int)
        nuevas, repetidas, sin_zona, actualizadas = 0, 0, 0, 0
        equipo = equipo or {}
        por_zona: Dict[str, int] = defaultdict(int)
        iso = ahora.isoformat(timespec="seconds")
        for f in filas:
            doc = f["doc"]
            if doc in d["facturas"]:
                if proceso != "Facturas":
                    d["facturas"][doc]["proc"] = proceso                 # el layout de Intercos / Complementos manda: un folio que ya estaba cargado pasa a ese proceso (y a sus tipificaciones)
                est_f = f.get("estatus")
                previos = _movs_de(d, doc)
                ant = previos[-1] if previos else None
                if est_f and est_f != INICIAL and ant and ant["est"] != est_f:
                    emp, nom = _quien(f.get("quien", ""), equipo)
                    if proceso != "Facturas" and emp:
                        d["facturas"][doc]["ag"] = emp
                    d["movs"].append({"doc": doc, "est": est_f, "cuando": iso, "ag": emp, "nombre": nom, "auto": not emp, "lote": lid, "fuente": "tracker",
                                      "com": (f.get("nota") or "Estatus actualizado desde el tracker de Mesa de control.")[:1000], "medio": "",
                                      "inicio": ant["cuando"], "previo": ant["est"], "reabre": bool(cierra(ant["est"], proceso) and not cierra(est_f, proceso))})
                    actualizadas += 1
                else:
                    repetidas += 1
                    if proceso != "Facturas" and f.get("quien"):
                        emp_q = _quien(f["quien"], equipo)[0]
                        if emp_q:
                            d["facturas"][doc]["ag"] = emp_q                      # el layout dice quién la trabaja: él la lleva en Producción
                continue
            z = zona_defecto or f.get("zona") or ""
            if not z and proceso == "Facturas":
                sin_zona += 1
            ags = asign.get(z) or []
            ag = ags[rr[z] % len(ags)] if ags else ""
            rr[z] += 1
            if proceso != "Facturas":
                ag = _quien(f.get("quien", ""), equipo)[0]                               # en estos procesos la producción es de quien el layout marca, no del reparto por zona
            d["facturas"][doc] = {"doc": doc, "zona": z, "proc": proceso, "ag": ag, "cliente": f["cliente"], "folio": f["folio"], "moneda": f["moneda"], "po": f["po"],
                                  "categoria": f["categoria"], "vendedor": f["vendedor"], "lote": lid, "carga": iso, "fecha_lote": fecha_lote, "fuera_de_lote": False}
            est0 = (f.get("estatus") or INICIAL) if modo == "tracker" else INICIAL                                                          # lo que Janet ya tenía en el tracker; no cuenta como producción de un ejecutivo
            mov0 = {"doc": doc, "est": est0, "cuando": iso, "ag": "", "nombre": "Carga del lote" if est0 == INICIAL else "Estatus del tracker", "auto": True, "lote": lid}
            if f.get("quien") and est0 != INICIAL:
                mov0["nombre"] = _quien(f["quien"], equipo)[1]                                         # quién la había trabajado antes de la carga (sin contar como su producción)
            if f.get("nota"):
                mov0["com"] = f["nota"][:1000]
            d["movs"].append(mov0)
            nuevas += 1
            por_zona[z or "—"] += 1
        d["lotes"].append({"id": lid, "archivo": archivo, "autor": autor, "cuando": iso, "fecha": fecha_lote, "filas": len(filas), "nuevas": nuevas, "repetidas": repetidas, "actualizadas": actualizadas, "modo": modo, "proceso": proceso, "por_zona": dict(por_zona)})
        _guardar(slug, d)
    _sync(slug)
    return {"lote": lid, "filas": len(filas), "nuevas": nuevas, "repetidas": repetidas, "actualizadas": actualizadas, "modo": modo, "proceso": proceso, "sin_zona": sin_zona, "por_zona": dict(por_zona)}


# ------------------------------------------------------------------ historial
def _movs_de(d: Dict[str, Any], doc: str) -> List[Dict[str, Any]]:
    return sorted([m for m in d["movs"] if m["doc"] == doc], key=lambda m: m["cuando"])


def _historial(movs: List[Dict[str, Any]], ahora: dt.datetime, proc: str = "") -> Dict[str, Any]:
    """Cada movimiento dura hasta el siguiente; el último sigue corriendo mientras la factura esté pendiente. Tiempo corrido (fines de semana incluidos)."""
    out = []
    for i, m in enumerate(movs):
        ini = _t(m["cuando"])
        if i + 1 < len(movs):
            seg: Optional[float] = (_t(movs[i + 1]["cuando"]) - ini).total_seconds()
            corre = False
        elif cierra(m["est"], proc):
            seg, corre = None, False
        else:
            seg, corre = (ahora - ini).total_seconds(), True
        out.append(dict(m, dur_s=seg, dur=texto_duracion(seg), corre=corre, cierra=cierra(m["est"], proc), dueno=dueno(m["est"])))
    total = None
    if movs:
        fin = _t(movs[-1]["cuando"]) if cierra(movs[-1]["est"], proc) else ahora
        total = (fin - _t(movs[0]["cuando"])).total_seconds()
    ult = out[-1] if out else None
    return {"movs": out, "actual": ult["est"] if ult else None, "cerrada": bool(ult and ult["cierra"]), "desde": ult["cuando"] if ult else None,
            "lleva_s": ult["dur_s"] if ult and ult["corre"] else None, "lleva": ult["dur"] if ult and ult["corre"] else "", "total_s": total, "total": texto_duracion(total),
            "dueno": ult["dueno"] if ult else ""}


def estado(slug: str, doc: str, ahora: dt.datetime) -> Optional[Dict[str, Any]]:
    d = _cargar(slug)
    doc = doc.strip()
    f = d["facturas"].get(doc)
    if not f:
        bajo = {k.lower(): k for k in d["facturas"]}
        k = bajo.get(doc.lower())
        f = d["facturas"].get(k) if k else None
    if not f and len(doc) >= 4:                                                # solo el número («0020053») o el folio: si hay una sola factura que coincide, es esa
        t = doc.lower()
        c = [x for x in d["facturas"].values() if t in x["doc"].lower() or t == str(x.get("folio") or "").strip().lower()]
        f = c[0] if len(c) == 1 else None
    if not f:
        return None
    return dict(f, opciones=opciones_de(f.get("proc") or ""), **_historial(_movs_de(d, f["doc"]), ahora, f.get("proc") or ""), consultas=[c for c in d.get("consultas", []) if c["doc"] == f["doc"]][-10:])


def crear_nueva(slug: str, doc: str, ag: str, nombre: str, zona: str, ahora: dt.datetime) -> Dict[str, Any]:
    """Factura que no venía en ningún lote (ni en la precarga del mes): el ejecutivo la marca como nueva y desde ahí se rastrea. Queda en «Sin acción» y en la bitácora."""
    doc = doc.strip()
    if not doc:
        raise ValueError("Falta la factura.")
    with _LOCK:
        d = _cargar(slug)
        if doc in d["facturas"] or doc.lower() in {k.lower() for k in d["facturas"]}:
            raise ValueError("Esa factura ya existe: búscala para ver su historial.")
        iso = ahora.isoformat(timespec="seconds")
        d["facturas"][doc] = {"doc": doc, "zona": (zona or "").upper(), "ag": str(ag), "cliente": "", "folio": "", "moneda": "", "po": "", "categoria": "", "vendedor": "", "lote": 0,
                              "carga": iso, "fuera_de_lote": True}
        d["movs"].append({"doc": doc, "est": INICIAL, "cuando": iso, "ag": str(ag), "nombre": nombre, "auto": False, "com": "Factura nueva: no venía en el lote.",
                          "medio": "", "inicio": iso, "previo": "", "reabre": False, "nueva": True})
        _guardar(slug, d)
    _sync(slug)
    return estado(slug, doc, ahora) or {}


def registrar(slug: str, doc: str, est: str, ag: str, nombre: str, ahora: dt.datetime, comentarios: str = "", medio: str = "") -> Dict[str, Any]:
    if est not in _POR_NOMBRE:
        raise ValueError("Esa tipificación no existe.")
    if est == INICIAL:
        raise ValueError("«Sin acción» es solo el estado con el que nace la factura: no se puede volver a él.")
    if not comentario_valido(comentarios):
        raise ValueError("Escribe un comentario con palabras: qué pasó y qué sigue. No basta con números o signos.")
    doc = doc.strip()
    if not doc:
        raise ValueError("Falta la factura.")
    with _LOCK:
        d = _cargar(slug)
        f = d["facturas"].get(doc)
        iso = ahora.isoformat(timespec="seconds")
        if not f:
            raise ValueError("Esa factura no está cargada. Márcala como nueva primero.")
        if f.get("proc") in _RESTRINGIDOS and est not in _RESTRINGIDOS[f["proc"]][0]:
            raise ValueError(f"Las piezas de {f['proc']} solo llevan: " + ", ".join(_RESTRINGIDOS[f["proc"]][0]) + ".")
        previos = _movs_de(d, doc)
        ant = previos[-1] if previos else None
        d["movs"].append({"doc": doc, "est": est, "cuando": iso, "ag": str(ag), "nombre": nombre, "auto": False, "com": comentarios.strip()[:1000], "medio": medio if medio in MEDIOS else "",
                          "inicio": ant["cuando"] if ant else iso, "previo": ant["est"] if ant else "", "reabre": bool(ant and cierra(ant["est"], f.get("proc") or "") and not cierra(est, f.get("proc") or ""))})
        if ag:
            f["ag"] = str(ag)
        _guardar(slug, d)
    _sync(slug)
    return estado(slug, doc, ahora) or {}


# ------------------------------------------------------------------ factura que el ejecutivo tiene abierta (estado «Trabajando»)
def _consulta(d: Dict[str, Any], t: Dict[str, Any], num: str, nombre: str, hasta: dt.datetime) -> Dict[str, Any]:
    """Tiempo con una factura abierta SIN tipificarla: queda como consulta (parche 19.0.8)."""
    ini = _t(t["desde"])
    c = {"doc": t["doc"], "ag": str(num), "nombre": nombre or t.get("nombre", ""), "desde": t["desde"], "hasta": hasta.isoformat(timespec="seconds"), "seg": max(0, int((hasta - ini).total_seconds()))}
    d.setdefault("consultas", []).append(c)
    return c


def abrir_trabajo(slug: str, num: str, doc: str, ahora: dt.datetime, nombre: str = "") -> None:
    """Abre la factura que consulta o trabaja. Si ya tenía otra abierta sin tipificar, ese tiempo queda como consulta; si es la misma, el reloj sigue donde iba."""
    with _LOCK:
        d = _cargar(slug)
        prev = d.setdefault("trabajo", {}).get(str(num))
        if prev and prev["doc"] == doc.strip():
            return
        if prev:
            _consulta(d, prev, num, prev.get("nombre", "") or nombre, ahora)
        d["trabajo"][str(num)] = {"doc": doc.strip(), "desde": ahora.isoformat(timespec="seconds"), "nombre": nombre}
        _guardar(slug, d)


def regresar_trabajo(slug: str, num: str, nombre: str, ahora: dt.datetime) -> Optional[Dict[str, Any]]:
    """«Regresar»: cierra la factura abierta sin pedir tipificación; el tiempo queda como consulta. None si no había ninguna abierta."""
    with _LOCK:
        d = _cargar(slug)
        t = d.get("trabajo", {}).pop(str(num), None)
        if not t:
            return None
        c = _consulta(d, t, num, nombre or t.get("nombre", ""), ahora)
        _guardar(slug, d)
    return c


def cerrar_trabajo(slug: str, num: str) -> None:
    with _LOCK:
        d = _cargar(slug)
        if d.get("trabajo", {}).pop(str(num), None) is not None:
            _guardar(slug, d)


def trabajo_de(slug: str, num: str) -> Optional[str]:
    t = _cargar(slug).get("trabajo", {}).get(str(num))
    return t["doc"] if t else None


def trabajo_desde(slug: str, num: str) -> Optional[str]:
    t = _cargar(slug).get("trabajo", {}).get(str(num))
    return t["desde"] if t else None


# ------------------------------------------------------------------ Producción y Pendientes (se derivan de las facturas)
def _sync(slug: str) -> None:
    try:
        sincronizar_produccion(slug)
    except Exception:                                                                              # noqa: BLE001  — la trazabilidad nunca se cae por la producción
        pass


def sincronizar_produccion(slug: str) -> int:
    """Cada factura es una pieza de Producción: llega con la carga del lote; está Resuelta cuando se cierra (enviada, enviada portal o pagada), Pendiente si su siguiente acción
    es de Mesa de control y Escalada si está en otra área (ejecutivo de crédito, vendedor, ventas...). Reabrir una factura la regresa a Pendiente/Escalada."""
    from app.produccion import motor as P
    reasignar(slug)
    d = _cargar(slug)
    cfg = P.config(slug)
    if cfg and cfg.get("procesos_modo") != "si":                                      # campañas ya configuradas: Producción pasa a llevar los procesos sin tocar lo demás
        P._escribir(P._ruta(slug, "config"), dict(cfg, procesos_modo="si", procesos=list(PROCESOS), sla_procesos=cfg.get("sla_procesos") or {}))
    if not cfg:
        zonas = sorted({f["zona"] for f in d["facturas"].values() if f["zona"]} | set((d["config"].get("asignacion") or {}).keys()) | set(ZONAS_BASE))
        er, datos = P.validar_config({"unidad": "facturas", "pendientes": True, "horas": True, "zonas_modo": "varias", "zonas": ", ".join(zonas), "procesos_modo": "si", "procesos": ", ".join(PROCESOS)})
        if er or not datos:
            return 0
        P.guardar_config(slug, datos, "facturas")
    por_doc: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for m in d["movs"]:
        por_doc[m["doc"]].append(m)
    piezas = []
    for doc, f in d["facturas"].items():
        movs = sorted(por_doc[doc], key=lambda m: m["cuando"])
        if not movs:
            continue
        ult = movs[-1]
        cerrada = cierra(ult["est"], f.get("proc") or "")
        est = "Resuelto" if cerrada else ("Pendiente" if dueno(ult["est"]) == "Mesa de control" else "Escalado")
        fl = f.get("fecha_lote") or f["carga"][:10]
        ll = f["carga"] if fl == f["carga"][:10] else f"{fl}T23:59:00"                               # un lote de otro día pertenece al mes de esa fecha
        piezas.append({"id": doc, "ll": ll, "ci": ult["cuando"] if cerrada else None, "est": est, "zona": f["zona"], "ag": f.get("ag") or "", "proc": f.get("proc") or "Facturas", "lote": 1})
    with P._LOCK:
        st = P._estado_datos(slug)
        st["piezas"], st["dias"] = piezas, []
        if not st["lotes"]:
            st["lotes"] = [{"id": 1, "archivo": "Facturas (cargas del supervisor y movimientos de los ejecutivos)", "autor": "facturas", "autor_nombre": "Trazabilidad de facturas",
                            "cuando": dt.datetime.now().isoformat(timespec="seconds"), "filas": len(piezas), "demo": False, "actualizadas": 0, "previos": []}]
        P._escribir(P._ruta(slug, "piezas"), st)
    return len(piezas)


# ------------------------------------------------------------------ consultas
def pendientes(slug: str, ahora: dt.datetime, zonas: Optional[List[str]] = None, ag: str = "", todas: bool = False) -> List[Dict[str, Any]]:
    d = _cargar(slug)
    por_doc: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for m in d["movs"]:
        por_doc[m["doc"]].append(m)
    out = []
    for doc, f in d["facturas"].items():
        if zonas and f["zona"] not in zonas:
            continue
        if ag and f.get("ag") != str(ag) and not todas:
            continue
        movs = sorted(por_doc[doc], key=lambda m: m["cuando"])
        if not movs:
            continue
        ult = movs[-1]
        if cierra(ult["est"], f.get("proc") or ""):
            continue
        seg = (ahora - _t(ult["cuando"])).total_seconds()
        orig = (ahora - _t(movs[0]["cuando"])).total_seconds()
        origen = (f.get("fecha_lote") or f["carga"][:10])[:10]
        out.append({"doc": doc, "zona": f["zona"], "ag": f.get("ag") or "", "cliente": f["cliente"], "est": ult["est"], "origen": origen, "mes_origen": origen[:7], "proc": f.get("proc") or "Facturas", "dueno": dueno(ult["est"]), "desde": ult["cuando"],
                    "lleva_s": seg, "lleva": texto_duracion(seg), "total_s": orig, "total": texto_duracion(orig), "movs": len([m for m in movs if not m.get("auto")]),
                    "sin_tocar": all(m.get("auto") for m in movs)})
    out.sort(key=lambda x: -x["lleva_s"])
    return out


def meses_con_movimientos(slug: str) -> List[str]:
    return sorted({m["cuando"][:7] for m in _cargar(slug)["movs"]}, reverse=True)


def resumen(slug: str, ahora: dt.datetime) -> Dict[str, Any]:
    d = _cargar(slug)
    pend = pendientes(slug, ahora)
    emb: Dict[str, Dict[str, Any]] = {}
    for p in pend:
        e = emb.setdefault(p["est"], {"est": p["est"], "dueno": p["dueno"], "n": 0, "suma": 0.0, "max": 0.0})
        e["n"] += 1
        e["suma"] += p["lleva_s"]
        e["max"] = max(e["max"], p["lleva_s"])
    embudo = sorted(({"est": e["est"], "dueno": e["dueno"], "n": e["n"], "prom": texto_duracion(e["suma"] / e["n"]), "prom_s": e["suma"] / e["n"], "max": texto_duracion(e["max"])} for e in emb.values()),
                    key=lambda x: (-x["n"], x["est"]))
    por_zona: Dict[str, Dict[str, int]] = defaultdict(lambda: {"total": 0, "abiertas": 0, "cerradas": 0, "sin_tocar": 0})
    por_proceso: Dict[str, Dict[str, int]] = {pr: {"total": 0, "abiertas": 0, "cerradas": 0} for pr in PROCESOS}
    for doc, f in d["facturas"].items():
        pr = f.get("proc") or "Facturas"
        por_proceso.setdefault(pr, {"total": 0, "abiertas": 0, "cerradas": 0})["total"] += 1
        if pr == "Facturas":
            por_zona[f["zona"] or "—"]["total"] += 1
    for p in pend:
        pr = p.get("proc") or "Facturas"
        por_proceso.setdefault(pr, {"total": 0, "abiertas": 0, "cerradas": 0})["abiertas"] += 1
        if pr == "Facturas":                                                            # las tarjetas de zona son de Facturas; Intercos y Complementos tienen las suyas por proceso
            z = por_zona[p["zona"] or "—"]
            z["abiertas"] += 1
            z["sin_tocar"] += 1 if p["sin_tocar"] else 0
    for z in por_zona.values():
        z["cerradas"] = z["total"] - z["abiertas"]
    for x in por_proceso.values():
        x["cerradas"] = x["total"] - x["abiertas"]
    por_est: Dict[str, int] = defaultdict(int)
    for p in pend:
        por_est[p["est"]] += 1
    mes_hoy = ahora.date().isoformat()[:7]
    arr: Dict[str, int] = defaultdict(int)
    for p in pend:
        if p["mes_origen"] < mes_hoy:
            arr[p["mes_origen"]] += 1
    return {"arrastre": {"total": sum(arr.values()), "por_mes": sorted(([k, v] for k, v in arr.items()), reverse=True)}, "por_proceso": por_proceso, "total": len(d["facturas"]), "abiertas": len(pend), "cerradas": len(d["facturas"]) - len(pend), "por_zona": dict(por_zona),
            "por_estatus": sorted(([k, v] for k, v in por_est.items()), key=lambda kv: -kv[1]), "embudo": embudo, "meses": meses_con_movimientos(slug),
            "lotes": list(reversed(d["lotes"]))[:10]}


# ------------------------------------------------------------------ bitácora (formato del Concentrado + tiempo por fase)
def bitacora_xlsx(slug: str, nombre_camp: str, ahora: dt.datetime, zonas: Optional[List[str]] = None, ag: str = "", nombres: Optional[Dict[str, str]] = None, mes: str = "") -> Tuple[bytes, str]:
    """Con mes (AAAA-MM) el Concentrado trae los movimientos hechos ese mes (el cierre de una factura de noviembre hecho en diciembre sale en diciembre) y «Tiempo por fase»
    reparte el tiempo de cada factura entre las fases solo dentro del mes."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from app.xlsx_seguro import proteger_libro

    nombres = nombres or {}
    d = _cargar(slug)
    docs = [doc for doc, f in d["facturas"].items() if (not zonas or f["zona"] in zonas) and (not ag or f.get("ag") == str(ag))]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Concentrado"
    cab = ["Zona", "Fecha y hora de guarda", "Ejecutivo", "Tipo de contacto", "Cust_Name", "Document", "Folio Iscala", "currency", "PO", "Categoría", "Vendedor", "Estatus anterior",
           "Estatus actual", "Dueño de la siguiente acción", "Comentarios Mesa de Control",
           "Fecha de ingreso (carga del lote)", "Fecha del último movimiento", "Tiempo desde el último movimiento", "Reabierta"]
    ws.append(cab)
    movs_ok: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    hist: Dict[str, Dict[str, Any]] = {}
    por_doc: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for m in d["movs"]:
        por_doc[m["doc"]].append(m)
    for doc in docs:
        h = _historial(sorted(por_doc[doc], key=lambda m: m["cuando"]), ahora, d["facturas"][doc].get("proc") or "")
        hist[doc] = h
        for m in h["movs"]:
            if not m.get("auto"):
                movs_ok.append((d["facturas"][doc], m))
    movs_ok.sort(key=lambda fm: fm[1]["cuando"])
    if mes:
        movs_ok = [fm for fm in movs_ok if fm[1]["cuando"][:7] == mes]
    for f, m in movs_ok:
        i = [x["cuando"] for x in hist[f["doc"]]["movs"]].index(m["cuando"])
        ant = hist[f["doc"]]["movs"][i - 1] if i > 0 else None
        ws.append([f["zona"], _fmt(m["cuando"]), nombres.get(m.get("ag", ""), m.get("nombre", "")), m.get("medio", ""), f["cliente"], f["doc"], f["folio"], f["moneda"], f["po"],
                   f["categoria"], f["vendedor"], m.get("previo", ""), m["est"], m["dueno"], m.get("com", ""), _fmt(f["carga"]),
                   _fmt(m.get("inicio", "")), ant["dur"] if ant else "", "Sí" if m.get("reabre") else ""])
    # hoja 2: una fila por factura, una columna de tiempo por fase (con mes: solo el tiempo que cayó dentro de ese mes)
    ws2 = wb.create_sheet("Tiempo por fase")
    if mes:
        y, mm = int(mes[:4]), int(mes[5:])
        v_ini, v_fin = dt.datetime(y, mm, 1), dt.datetime(y + (mm == 12), mm % 12 + 1, 1)
    else:
        v_ini, v_fin = dt.datetime(2000, 1, 1), dt.datetime(2999, 1, 1)
    acum_doc: Dict[str, Dict[str, float]] = {}
    for doc in docs:
        acum: Dict[str, float] = defaultdict(float)
        for x in hist[doc]["movs"]:
            ini = _t(x["cuando"])
            fin = ini + dt.timedelta(seconds=x["dur_s"]) if x["dur_s"] is not None else ini
            solape = (min(fin, v_fin) - max(ini, v_ini)).total_seconds()
            if solape > 0:
                acum[x["est"]] += solape
        if acum or any(m["cuando"][:7] == mes for m in hist[doc]["movs"] if not m.get("auto")) or not mes:
            acum_doc[doc] = acum
    fases = [n for n, _c, _d in CATALOGO if any(n in a for a in acum_doc.values()) or (not mes and any(any(x["est"] == n for x in hist[doc]["movs"]) for doc in docs))]
    ws2.append(["Zona", "Document", "Cust_Name", "Estatus actual", "¿Cerrada?", "Dueño", "Carga del lote", "Tiempo " + ("en el mes" if mes else "total")] + fases)
    for doc in sorted(acum_doc, key=lambda x: (d["facturas"][x]["zona"], x)):
        f, h, acum = d["facturas"][doc], hist[doc], acum_doc[doc]
        ws2.append([f["zona"], doc, f["cliente"], h["actual"], "Sí" if h["cerrada"] else "No", h["dueno"], _fmt(f["carga"]), texto_duracion(sum(acum.values())) if mes else h["total"]] +
                   [texto_duracion(acum[n]) if n in acum else "" for n in fases])
    # hoja «Resumen» (primera): de qué zona, mes y ejecutivo es este archivo
    rs = wb.create_sheet("Resumen", 0)
    zonas_txt = ", ".join(sorted({d["facturas"][x]["zona"] or "Sin zona" for x in docs})) or "—"
    quien_txt = (nombres.get(ag) or ag) if ag else "Todos"
    cerradas_mes = sum(1 for f, m in movs_ok if m["cierra"])
    rs.append([f"Bitácora de {nombre_camp}"])
    rs["A1"].font = Font(bold=True, size=14)
    rs.append(["Zona", zonas_txt])
    rs["A2"].font = rs["B2"].font = Font(bold=True)
    rs.append(["Mes", (MESES_TXT[int(mes[5:]) - 1] + " " + mes[:4]) if mes else "Todo el historial"])
    rs.append(["Ejecutivo", quien_txt])
    rs.append(["Generado", ahora.strftime("%d/%m/%Y %H:%M")])
    rs.append([])
    rs.append(["Facturas con movimientos", len({f["doc"] for f, _m in movs_ok})])
    rs.append(["Movimientos", len(movs_ok)])
    rs.append(["Cierres (enviada, enviada portal o pagada)", cerradas_mes])
    rs.append(["Pendientes al corte", sum(1 for x in docs if not hist[x]["cerrada"])])
    rs.append([])
    rs.append(["Zona", "Facturas", "Pendientes al corte", "Movimientos"])
    for cell in rs[rs.max_row]:
        cell.font = Font(bold=True)
    por_z: Dict[str, List[int]] = defaultdict(lambda: [0, 0, 0])
    for x in docs:
        z = d["facturas"][x]["zona"] or "Sin zona"
        por_z[z][0] += 1
        por_z[z][1] += 0 if hist[x]["cerrada"] else 1
    for f, _m in movs_ok:
        por_z[f["zona"] or "Sin zona"][2] += 1
    for z, (n, p_, mv) in sorted(por_z.items()):
        rs.append([z, n, p_, mv])
    rs.column_dimensions["A"].width = 46
    rs.column_dimensions["B"].width = 26
    rs.column_dimensions["C"].width = 20
    rs.column_dimensions["D"].width = 16
    for w in (ws, ws2):
        for c in w[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1F3A5F")
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for i in range(1, w.max_column + 1):
            w.column_dimensions[get_column_letter(i)].width = 22
        w.freeze_panes = "A2"
    wc = wb.create_sheet("Consultas")
    wc.append(["Fecha y hora (inicio)", "Fecha y hora (fin)", "Quién consultó", "Document", "Minutos"])
    for c in sorted(d.get("consultas", []), key=lambda x: x["desde"]):
        if c["doc"] in docs and (not mes or c["desde"][:7] == mes):
            wc.append([c["desde"].replace("T", " "), c["hasta"].replace("T", " "), nombres.get(c["ag"]) or c.get("nombre") or c["ag"], c["doc"], round(c["seg"] / 60, 1)])
    for cell in wc[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3A5F")
    for i in range(1, 6):
        wc.column_dimensions[get_column_letter(i)].width = 24
    wc.freeze_panes = "A2"
    proteger_libro(wb)
    b = io.BytesIO()
    wb.save(b)
    quien = (nombres.get(ag) or ag) if ag else (",".join(zonas) if zonas else "todas")
    return b.getvalue(), f"Bitacora_{_para_archivo(nombre_camp)}_{_para_archivo(quien)}_{mes or ahora.date().isoformat()}.xlsx"


def bitacoras_zip(slug: str, nombre_camp: str, ahora: dt.datetime, nombres: Optional[Dict[str, str]] = None, mes: str = "") -> Tuple[bytes, str]:
    """Todas las zonas a la vez: un Excel por zona dentro de un .zip (el navegador no deja bajar tres archivos de golpe)."""
    import zipfile
    d = _cargar(slug)
    zonas = sorted({f["zona"] for f in d["facturas"].values()})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for zona in zonas:
            b, nombre = bitacora_xlsx(slug, nombre_camp, ahora, [zona], "", nombres, mes)
            z.writestr(nombre.replace("__", "_SinZona_") if not zona else nombre, b)
    return buf.getvalue(), f"Bitacoras_{_para_archivo(nombre_camp)}_{mes or ahora.date().isoformat()}.zip"


def zonas_con_facturas(slug: str) -> List[str]:
    return sorted({f["zona"] for f in _cargar(slug)["facturas"].values()})


def _fmt(iso: str) -> str:
    try:
        return _t(iso).strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        return iso or ""
