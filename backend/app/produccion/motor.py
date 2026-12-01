"""Producción y Pendientes para cualquier campaña (prototipo 18.30, Sprint 1: perfil del supervisor).

Todas las campañas hacen lo mismo: me llega, hago, me queda pendiente. Cada una responde un cuestionario (unidad, pendientes, horas, zonas, SLA, capacidad) y
con eso se genera su layout y se calculan las mismas vistas que Conekta (recibidos por día, comparación de meses, pendientes por antigüedad, zonas).

Una pieza = una fila: {id, ll (llegada, ISO con o sin hora), ci (cierre, ISO con o sin hora o None), est, zona, ag, lote}.
Prototipo: se guarda en JSON bajo el directorio de datos de Asistencia (produccion/<slug>_config.json y <slug>_piezas.json). Conekta no pasa por aquí.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import random
import re
import threading
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from app.asistencia import store as astore

_LOCK = threading.Lock()
ZONAS_MODO = ("no", "una", "varias")


def _dir() -> str:
    d = os.path.join(astore.data_dir(), "produccion")
    os.makedirs(d, exist_ok=True)
    return d


def _ruta(slug: str, que: str) -> str:
    return os.path.join(_dir(), f"{re.sub(r'[^a-z0-9_]', '', slug.lower())}_{que}.json")


def _leer(ruta: str, defecto: Any) -> Any:
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return defecto


def _escribir(ruta: str, dato: Any) -> None:
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dato, f, ensure_ascii=False)
    os.replace(tmp, ruta)


# ------------------------------------------------------------------ configuración (el cuestionario)
UNIDADES = {"Tickets": "ticket", "Facturas": "factura", "Tarjetas": "tarjeta", "Vouchers": "voucher", "Contracargos": "contracargo", "Pedidos": "pedido", "Órdenes": "orden",
            "Guías": "guía", "Paquetes": "paquete", "Solicitudes": "solicitud", "Casos": "caso", "Reportes": "reporte", "Aclaraciones": "aclaración", "Cobros": "cobro",
            "Pagos": "pago", "Cheques": "cheque", "Documentos": "documento", "Citas": "cita", "Llamadas": "llamada", "Correos": "correo", "Trámites": "trámite",
            "Reclamaciones": "reclamación", "Devoluciones": "devolución", "Entregas": "entrega", "Envíos": "envío", "Remesas": "remesa", "Notas de crédito": "nota de crédito"}
SLA_UNIDADES = {"minutos": "minutos", "horas": "horas", "dias_habiles": "días hábiles", "dias": "días naturales", "semanas": "semanas", "ninguno": ""}


def _sin_acentos_ascii(t: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", str(t or "")) if unicodedata.category(ch) != "Mn")


def _sin_acentos(t: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", t) if unicodedata.category(ch) != "Mn").lower()


def corregir_unidad(txt: Any) -> str:
    """Deja el nombre de lo que manejan limpio y con mayúscula inicial; si se parece mucho a uno conocido («targetas», «facturass», «contra cargos») lo corrige."""
    import difflib
    t = " ".join(str(txt or "").replace("_", " ").split())[:30]
    if not t:
        return ""
    clave = _sin_acentos(t)
    base = {_sin_acentos(k): k for k in UNIDADES}
    base.update({_sin_acentos(k).replace(" ", ""): k for k in UNIDADES})                     # «contra cargos» y «contracargos»
    if clave in base or clave.replace(" ", "") in base:
        return base.get(clave) or base[clave.replace(" ", "")]
    cerca = difflib.get_close_matches(clave.replace(" ", ""), list(base), n=1, cutoff=0.8)
    if cerca:
        return base[cerca[0]]
    return t[0].upper() + t[1:].lower() if t.isupper() or t.islower() else t[0].upper() + t[1:]


def _singular(p: str) -> str:
    if p in UNIDADES:
        return UNIDADES[p]
    p = p.strip().lower()
    if p.endswith("es") and len(p) > 4 and p[-3] in "znjrdl":
        return p[:-2]
    return p[:-1] if p.endswith("s") and len(p) > 3 else p


def separar_zonas(texto: Any) -> List[str]:
    """Una zona por elemento, separadas por COMA (también punto y coma, diagonal o renglón); en MAYÚSCULAS y sin repetir. Una «y» no separa: «Guadalajara y Tequila» es una sola zona
    hasta que quien captura la separe con coma (el cuestionario se lo pregunta)."""
    out: List[str] = []
    for z in re.split(r"\s*(?:,|;|/|\n)\s*", str(texto or "")):
        z = corregir_zona(z)
        if z and z not in out:
            out.append(z)
    return out[:12]


def separar_lista(texto: Any, mayusculas: bool = False) -> List[str]:
    """Elementos separados por COMA (también punto y coma, diagonal o renglón), sin repetir. Con mayusculas=True va todo en MAYÚSCULAS (zonas); si no, solo con inicial mayúscula (procesos)."""
    out: List[str] = []
    for z in re.split(r"\s*(?:,|;|/|\n)\s*", str(texto or "")):
        z = " ".join(z.split())[:40]
        z = z.upper() if mayusculas else (z[:1].upper() + z[1:])
        if z and z not in out:
            out.append(z)
    return out[:12]


def corregir_zona(z: str) -> str:
    """Las zonas van siempre en MAYÚSCULAS («mty» -> «MTY», «Monterrey» -> «MONTERREY»): así no se confunden con una palabra y el corrector del teléfono no las cambia."""
    return " ".join(str(z).split())[:30].upper()


def sla_de(c: Dict[str, Any], proc: Optional[str] = None) -> Tuple[str, int]:
    """(unidad, valor) del SLA de un proceso (cada proceso puede tener el suyo); sin proceso o sin SLA propio vale el general de la campaña."""
    sp = (c.get("sla_procesos") or {}).get(proc or "")
    if sp:
        return sp.get("unidad") or "dias_habiles", sp.get("valor") or 0
    return c.get("sla_unidad") or "dias_habiles", c.get("sla_valor") or c.get("sla_dias") or 3


def hay_sla(c: Dict[str, Any]) -> bool:
    return c.get("sla_unidad") not in (None, "ninguno") or any((v or {}).get("unidad") not in (None, "ninguno") for v in (c.get("sla_procesos") or {}).values())


def sla_texto(c: Dict[str, Any], proc: Optional[str] = None) -> str:
    u, v = sla_de(c, proc)
    if u == "ninguno":
        return ""
    nombre = SLA_UNIDADES.get(u, "días hábiles")
    if v == 1:
        nombre = {"minutos": "minuto", "horas": "hora", "días hábiles": "día hábil", "días naturales": "día natural", "semanas": "semana"}.get(nombre, nombre)
    return f"{v} {nombre}"


def sla_resumen_texto(c: Dict[str, Any]) -> str:
    """El SLA de la campaña en una frase; con procesos, el de cada uno («Contracargos: 2 semanas; Complementos: 3 días hábiles»)."""
    if c.get("procesos_modo") == "si" and c.get("sla_procesos"):
        return "; ".join(f"{p}: {sla_texto(c, p) or 'sin SLA'}" for p in c.get("procesos") or [])
    return sla_texto(c)


def validar_config(raw: Dict[str, Any]) -> Tuple[List[str], Optional[Dict[str, Any]]]:
    er: List[str] = []
    plural = corregir_unidad(raw.get("unidad"))
    if not plural:
        er.append("Escribe qué manejan en la campaña, por ejemplo «Facturas».")
    modo = str(raw.get("zonas_modo") or "no")
    if modo not in ZONAS_MODO:
        modo = "no"
    zonas = separar_zonas(raw.get("zonas")) if modo != "no" else []
    if modo != "no" and not zonas:
        er.append("Escribe al menos una zona, por ejemplo «MTY, CDMX».")
    pmodo = "si" if str(raw.get("procesos_modo") or "no") == "si" else "no"
    procesos = separar_lista(raw.get("procesos")) if pmodo == "si" else []
    if pmodo == "si" and len(procesos) < 2:
        er.append("Escribe al menos dos procesos separados por coma, por ejemplo «Contracargos, Complementos».")
    unidad = str(raw.get("sla_unidad") or "dias_habiles")
    if unidad not in SLA_UNIDADES:
        unidad = "dias_habiles"
    try:
        valor = int(raw.get("sla_valor") or 3)
    except (TypeError, ValueError):
        valor = 0
    tope = {"minutos": 600, "horas": 240}.get(unidad, 90)
    if unidad != "ninguno" and not 1 <= valor <= tope:
        er.append(f"El tiempo del SLA va de 1 a {tope} {SLA_UNIDADES[unidad]}.")
    sla_p: Dict[str, Dict[str, Any]] = {}
    if pmodo == "si":                                                                           # un SLA por proceso (el general sirve de base para los que no traigan el suyo)
        rawp = raw.get("sla_procesos") if isinstance(raw.get("sla_procesos"), dict) else {}
        for nombre in procesos:
            r = rawp.get(nombre) if isinstance(rawp.get(nombre), dict) else {}
            u = str(r.get("unidad") or unidad)
            u = u if u in SLA_UNIDADES else unidad
            try:
                v = int(r.get("valor") or valor)
            except (TypeError, ValueError):
                v = 0
            tp = {"minutos": 600, "horas": 240}.get(u, 90)
            if u != "ninguno" and not 1 <= v <= tp:
                er.append(f"El SLA de «{nombre}» va de 1 a {tp} {SLA_UNIDADES[u]}.")
            sla_p[nombre] = {"unidad": u, "valor": v if u != "ninguno" else 0}
    hay = unidad != "ninguno" or any(x["unidad"] != "ninguno" for x in sla_p.values())
    try:
        meta = int(raw.get("sla_meta") or 90)
    except (TypeError, ValueError):
        meta = 0
    if hay and not 1 <= meta <= 100:
        er.append("La meta de cumplimiento del SLA va de 1 a 100 %.")
    if er:
        return er, None
    if plural not in UNIDADES and not plural.lower().endswith("s"):
        plural = plural + ("es" if plural[-1].lower() in "znjrdl" else "s")
    return [], {"unidad_p": plural, "unidad_s": _singular(plural), "pendientes": bool(raw.get("pendientes", True)), "horas": bool(raw.get("horas", True)),
                "zonas_modo": modo, "zonas": zonas, "procesos_modo": pmodo, "procesos": procesos, "sla_unidad": unidad, "sla_valor": valor if unidad != "ninguno" else 0,
                "sla_procesos": sla_p, "hay_sla": hay, "sla_meta": meta if hay else 0}


def config(slug: str) -> Optional[Dict[str, Any]]:
    return _leer(_ruta(slug, "config"), None)


def guardar_config(slug: str, datos: Dict[str, Any], autor: str) -> Dict[str, Any]:
    c = dict(datos, vigente_desde=dt.date.today().isoformat(), autor=autor)
    with _LOCK:
        _escribir(_ruta(slug, "config"), c)
    return c


def quitar_config(slug: str) -> None:
    for que in ("config", "piezas"):
        try:
            os.remove(_ruta(slug, que))
        except OSError:
            pass


# ------------------------------------------------------------------ layout (Excel que baja la supervisora)
ESTADOS = ["Pendiente", "Escalado", "Resuelto"]                  # todo lo que no está resuelto está pendiente; Escalado y Pendiente viajan a Pendientes
ALIAS_ESTADO = {"abierto": "Pendiente", "en proceso": "Pendiente", "en espera": "Pendiente", "pendiente": "Pendiente", "escalado": "Escalado", "resuelto": "Resuelto"}


def _col_folio(c: Dict[str, Any]) -> str:
    """Encabezado de la columna del identificador: «Folio» cuando la unidad es folio (evita «Folio de folio»), «Folio de pedido», etc. en los demás casos."""
    u = c.get("unidad_s") or ""
    return "Folio" if u.strip().lower() == "folio" else f"Folio de {u}"


def columnas(c: Dict[str, Any]) -> List[str]:
    if c.get("horas"):
        cols = ["No. de Empleado", "Nombre del agente", _col_folio(c), "Fecha de llegada", "Hora de llegada", "Fecha de término", "Hora de término", "Estado"]
        cols += ["Proceso"] if c.get("procesos_modo") == "si" else []
        return cols + (["Zona"] if c.get("zonas_modo") != "no" else [])
    cols = ["Fecha", "Recibidos", "Resueltos"]
    if c.get("pendientes"):
        cols.append("Pendientes al cierre")
    if c.get("zonas_modo") != "no":
        cols.append("Zona")
    return cols


def plantilla_xlsx(nombre: str, c: Dict[str, Any], equipo: Optional[Dict[str, str]] = None) -> bytes:
    """Hoja 1 «Instrucciones», hoja 2 «Layout» (con listas desplegables y el nombre del agente que se llena solo) y hoja 3 «Equipo» (de donde sale ese nombre)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    equipo = equipo or {}
    wb = Workbook()
    ins = wb.active
    ins.title = "Instrucciones"
    ws = wb.create_sheet("Layout")
    eq = wb.create_sheet("Equipo")
    cols = columnas(c)
    ws.append(cols)
    azul, gris = PatternFill("solid", fgColor="1C3F6E"), PatternFill("solid", fgColor="EEF1F7")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = azul
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    hoy = dt.date.today()
    zona = (c.get("zonas") or [""])[0]
    emp = next(iter(equipo), "")
    n_filas = 500
    if c.get("horas"):
        proc = (c.get("procesos") or [""])[0]
        extra = ([proc] if c.get("procesos_modo") == "si" else []) + ([zona] if c.get("zonas_modo") != "no" else [])
        ws.append([emp, None, "EJEMPLO-001", hoy, dt.time(9, 15), hoy, dt.time(11, 40), "Resuelto"] + extra)
        ws.append([emp, None, "EJEMPLO-002", hoy, dt.time(10, 5), None, None, "Pendiente"] + extra)
        for r in range(2, n_filas + 2):                                                                # lo que escriban como fecha u hora se queda como fecha u hora
            for col, fmt in (("D", "yyyy-mm-dd"), ("E", "hh:mm"), ("F", "yyyy-mm-dd"), ("G", "hh:mm")):
                ws[f"{col}{r}"].number_format = fmt
        eq.append(["No. de Empleado", "Nombre del agente"])
        for k, v in equipo.items():
            eq.append([k, v])
        ult = max(2, len(equipo) + 1)
        for r in range(2, n_filas + 2):                                                                # el nombre sale solo al poner el número de empleado
            ws.cell(r, 2, f'=IF(A{r}="","",IFERROR(VLOOKUP(A{r},Equipo!$A$2:$B${ult},2,FALSE),"No está en el equipo"))')
            ws.cell(r, 2).fill = gris
        if equipo:
            dv = DataValidation(type="list", formula1=f"=Equipo!$A$2:$A${ult}", allow_blank=True, showErrorMessage=True, errorTitle="No. de Empleado", error="Elige un número del equipo de esta campaña.")
            ws.add_data_validation(dv); dv.add(f"A2:A{n_filas + 1}")
        dv = DataValidation(type="list", formula1='"' + ",".join(ESTADOS) + '"', allow_blank=True, showErrorMessage=True, errorTitle="Estado", error="Elige uno de la lista.")
        ws.add_data_validation(dv); dv.add(f"H2:H{n_filas + 1}")
        for col in ("D", "F"):
            dd = DataValidation(type="date", operator="greaterThan", formula1="36526", allow_blank=True, showErrorMessage=True, errorTitle="Fecha", error="Pon una fecha válida (AAAA-MM-DD).")
            ws.add_data_validation(dd); dd.add(f"{col}2:{col}{n_filas + 1}")
        if c.get("procesos_modo") == "si" and c.get("procesos"):
            pcol = ws.cell(1, cols.index("Proceso") + 1).column_letter
            dp = DataValidation(type="list", formula1='"' + ",".join(c["procesos"]) + '"', allow_blank=True, showErrorMessage=True, errorTitle="Proceso", error="Elige un proceso de la lista: " + ", ".join(c["procesos"]) + ".")
            ws.add_data_validation(dp); dp.add(f"{pcol}2:{pcol}{n_filas + 1}")
        zcol = ws.cell(1, cols.index("Zona") + 1).column_letter if "Zona" in cols else "I"
    else:
        ws.append([hoy, 40, 36] + ([4] if c.get("pendientes") else []) + ([zona] if c.get("zonas_modo") != "no" else []))
        for r in range(2, n_filas + 2):
            ws[f"A{r}"].number_format = "yyyy-mm-dd"
        zcol = "E" if c.get("pendientes") else "D"
    if c.get("zonas_modo") != "no" and c.get("zonas"):
        dz = DataValidation(type="list", formula1='"' + ",".join(c["zonas"]) + '"', allow_blank=True, showErrorMessage=True, errorTitle="Zona", error="Elige una zona de la lista: " + ", ".join(c["zonas"]) + ".")
        ws.add_data_validation(dz); dz.add(f"{zcol}2:{zcol}{n_filas + 1}")
    for i in range(1, len(cols) + 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = 24
    eq.column_dimensions["A"].width = 18
    eq.column_dimensions["B"].width = 40
    ws.freeze_panes = "A2"
    uni = c["unidad_s"]
    txt = [f"Layout de {c['unidad_p']} · {nombre}", "",
           "Cómo usarlo", "1. Ve a la hoja «Layout» y borra las dos filas de ejemplo.",
           f"2. Captura una fila por {uni}." if c.get("horas") else f"2. Captura una fila por día (y por zona, si aplica).",
           "3. Guarda el archivo en Excel (.xlsx) y súbelo en el dashboard: ahí verás cómo quedaría antes de guardar.", "", "Columnas"]
    if c.get("horas"):
        txt += ["· No. de Empleado: elige de la lista. El nombre del agente aparece solo en la columna B (viene del equipo de la campaña).",
                f"· {_col_folio(c)}: el identificador de cada pieza. No se puede repetir.",
                "· Fecha y hora de llegada: cuándo entró la pieza a la campaña (fecha AAAA-MM-DD, hora HH:MM).",
                "· Fecha y hora de término: cuándo se resolvió. Si todavía no, déjalas vacías.",
                "· Estado: elige Resuelto, Escalado o Pendiente. Todo lo que no está resuelto está pendiente; Escalado y Pendiente se ven en la píldora Pendientes. «Resuelto» necesita fecha y hora de término."]
        if c.get("procesos_modo") == "si":
            txt.append("· Proceso: elige cuál trabajó el agente en esa pieza (" + ", ".join(c.get("procesos") or []) + "). Un mismo agente puede trabajar varios en el mismo día.")
    else:
        txt += ["· Fecha: el día (AAAA-MM-DD).", f"· Recibidos: cuántas {c['unidad_p'].lower()} llegaron ese día.", "· Resueltos: cuántas se resolvieron ese día."]
        if c.get("pendientes"):
            txt.append("· Pendientes al cierre: cuántas quedaron sin resolver al terminar el día.")
    if c.get("zonas_modo") != "no":
        txt.append("· Zona: elige de la lista (" + ", ".join(c.get("zonas") or []) + ").")
    for t in txt:
        ins.append([t])
    ins.column_dimensions["A"].width = 120
    ins["A1"].font = Font(bold=True, size=14)
    for r in (3, 8):
        ins.cell(r, 1).font = Font(bold=True)
    wb.active = 0
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _fecha(v: Any) -> Optional[dt.date]:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v or "").strip()[:10]
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        return None


def _hora(v: Any) -> str:
    if isinstance(v, dt.datetime):
        return v.strftime("%H:%M")
    if isinstance(v, dt.time):
        return v.strftime("%H:%M")
    m = re.match(r"^(\d{1,2}):(\d{2})", str(v or "").strip())
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m and int(m.group(1)) < 24 and int(m.group(2)) < 60 else ""


def leer_xlsx(contenido: bytes, c: Dict[str, Any], equipo: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Valida el Excel contra el layout de la campaña (hoja «Layout»). Devuelve {filas, errores, avisos}; no guarda nada."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    except Exception:                                                                    # noqa: BLE001
        return {"filas": [], "errores": ["No pude leer el archivo: sube el layout en .xlsx."], "avisos": []}
    ws = wb["Layout"] if "Layout" in wb.sheetnames else wb.worksheets[0]
    filas = [list(r) for r in ws.iter_rows(values_only=True)]
    if not filas:
        return {"filas": [], "errores": ["El archivo está vacío."], "avisos": []}
    esperadas = [x for x in columnas(c) if x != "Nombre del agente"]                    # el nombre lo calcula Excel; no se exige
    enc = [str(x or "").strip() for x in filas[0]]
    faltan = [x for x in esperadas if x not in enc]
    if faltan:
        return {"filas": [], "errores": ["Faltan columnas del layout: " + ", ".join(faltan) + ". Descarga el layout de esta campaña."], "avisos": []}
    ix = {x: enc.index(x) for x in esperadas}
    zonas = set(c.get("zonas") or [])
    equipo = equipo or {}
    out, er, av = [], [], []
    for n, f in enumerate(filas[1:], start=2):
        if not any(x not in (None, "") for x in f):
            continue
        g = lambda k: f[ix[k]] if ix[k] < len(f) else None                              # noqa: E731
        zona = corregir_zona(g("Zona") or "") if "Zona" in ix else ""
        if zona and zonas and zona not in zonas:
            er.append(f"Fila {n}: la zona «{zona}» no está en la configuración ({', '.join(sorted(zonas))}).")
            continue
        if c.get("horas"):
            fol = str(g(_col_folio(c)) or g(f"Folio de {c['unidad_s']}") or "").strip()
            ll, ci = _fecha(g("Fecha de llegada")), _fecha(g("Fecha de término"))
            hl, hc = _hora(g("Hora de llegada")), _hora(g("Hora de término"))
            emp = str(g("No. de Empleado") or "").strip()
            if emp.endswith(".0"):
                emp = emp[:-2]
            est_raw = str(g("Estado") or "").strip()
            est = ALIAS_ESTADO.get(est_raw.lower(), "") if est_raw else ("Resuelto" if ci else "Pendiente")           # los nombres viejos (Abierto, En proceso, En espera) cuentan como Pendiente
            proc = ""
            if c.get("procesos_modo") == "si":
                p_raw = " ".join(str(g("Proceso") or "").split())
                proc = next((x for x in c.get("procesos") or [] if x.lower() == p_raw.lower()), "")
                if not proc:
                    er.append(f"Fila {n}: " + (f"el proceso «{p_raw}» no está en la lista ({', '.join(c.get('procesos') or [])})." if p_raw else "elige el proceso que se trabajó."))
                    continue
            if not fol or not ll or not hl:
                er.append(f"Fila {n}: pon folio, fecha y hora de llegada.")
                continue
            if not est:
                er.append(f"Fila {n}: el estado «{est_raw}» no es válido. Usa: {', '.join(ESTADOS)}.")
                continue
            if equipo and emp and emp not in equipo:
                er.append(f"Fila {n}: el empleado {emp} no está en el equipo de esta campaña.")
                continue
            if ci and not hc:
                er.append(f"Fila {n}: tiene fecha de término pero no hora.")
                continue
            if est == "Resuelto" and not ci:
                er.append(f"Fila {n}: está «Resuelto» pero no tiene fecha y hora de término.")
                continue
            if est != "Resuelto" and ci:
                er.append(f"Fila {n}: tiene fecha de término pero su estado es «{est}»: solo lo resuelto tiene término.")
                continue
            if ci and dt.datetime.combine(ci, dt.time.fromisoformat(hc)) < dt.datetime.combine(ll, dt.time.fromisoformat(hl)):
                er.append(f"Fila {n}: el término es anterior a la llegada.")
                continue
            out.append({"id": fol, "ll": f"{ll.isoformat()}T{hl}", "ci": f"{ci.isoformat()}T{hc}" if ci else None, "est": est, "zona": zona, "ag": emp, "proc": proc})
        else:
            d = _fecha(g("Fecha"))
            try:
                rec, res = int(g("Recibidos") or 0), int(g("Resueltos") or 0)
            except (TypeError, ValueError):
                er.append(f"Fila {n}: Recibidos y Resueltos son números.")
                continue
            if not d or rec < 0 or res < 0:
                er.append(f"Fila {n}: pon una fecha válida y cantidades no negativas.")
                continue
            out.append({"dia": d.isoformat(), "rec": rec, "res": res, "pend": (int(g("Pendientes al cierre") or 0) if "Pendientes al cierre" in ix else None), "zona": zona})
    ids = [x["id"] for x in out if "id" in x]
    if len(ids) != len(set(ids)):
        av.append("Hay folios repetidos en el archivo: se conserva el último de cada uno.")
    if not out and not er:
        er.append("No hay filas para cargar.")
    return {"filas": out[:50000], "errores": er[:30], "n_errores": len(er), "avisos": av}


# ------------------------------------------------------------------ piezas y lotes
def _estado_datos(slug: str) -> Dict[str, Any]:
    return _leer(_ruta(slug, "piezas"), {"lotes": [], "piezas": [], "dias": []})


def cargar(slug: str, filas: List[Dict[str, Any]], archivo: str, autor: str, demo: bool = False, nombre: str = "") -> Dict[str, Any]:
    with _LOCK:
        d = _estado_datos(slug)
        lid = (max([x["id"] for x in d["lotes"]]) if d["lotes"] else 0) + 1
        con_id = [x for x in filas if "id" in x]
        previos: List[Dict[str, Any]] = []
        if con_id:
            ids = {x["id"] for x in con_id}
            previos = [p for p in d["piezas"] if p["id"] in ids]                          # lo que se reemplaza se guarda en la carga: al deshacerla, vuelve a quedar como estaba
            d["piezas"] = [p for p in d["piezas"] if p["id"] not in ids]                  # el último archivo manda: un folio que regresa (por ejemplo de Escalado) queda con su estado más reciente
            d["piezas"] += [dict(x, lote=lid) for x in {x["id"]: x for x in con_id}.values()]
        d["dias"] += [dict(x, lote=lid) for x in filas if "dia" in x]
        d["lotes"].append({"id": lid, "archivo": archivo, "autor": autor, "autor_nombre": nombre, "cuando": dt.datetime.now().isoformat(timespec="seconds"), "filas": len(filas), "demo": demo,
                           "actualizadas": len(previos), "previos": previos})
        _escribir(_ruta(slug, "piezas"), d)
    return {"lote": lid, "filas": len(filas)}


def deshacer_lote(slug: str, lote: int, autor: str = "") -> bool:
    """Deshace una carga sin borrarla del historial: queda marcada como revertida. Los folios que había actualizado vuelven a su versión anterior."""
    with _LOCK:
        d = _estado_datos(slug)
        l = next((x for x in d["lotes"] if x["id"] == lote), None)
        if not l or l.get("revertido"):
            return False
        previos = l.get("previos") or []
        d["piezas"] = [p for p in d["piezas"] if p.get("lote") != lote]
        d["dias"] = [p for p in d["dias"] if p.get("lote") != lote]
        ya = {p["id"] for p in d["piezas"]}
        d["piezas"] += [p for p in previos if p["id"] not in ya]                          # si una carga posterior no los volvió a tocar
        l.update(revertido=True, revertido_por=autor, revertido_en=dt.datetime.now().isoformat(timespec="seconds"), previos=[])
        _escribir(_ruta(slug, "piezas"), d)
    return True


def tiene_datos(slug: str) -> bool:
    d = _estado_datos(slug)
    return bool(d["piezas"] or d["dias"])


def lotes(slug: str) -> List[Dict[str, Any]]:
    return [{k: v for k, v in x.items() if k != "previos"} for x in list(reversed(_estado_datos(slug)["lotes"]))[:40]]


def fijar_modulo(slug: str, modulo: str, activo: bool) -> Optional[Dict[str, Any]]:
    """Enciende o apaga Pendientes o KPIs de una campaña sin borrar nada (se arman con los mismos datos de Producción)."""
    c = config(slug)
    if not c or modulo not in ("pendientes", "kpis"):
        return None
    c["pendientes" if modulo == "pendientes" else "kpis_activo"] = bool(activo)
    with _LOCK:
        _escribir(_ruta(slug, "config"), c)
    return c


def existentes(slug: str) -> Dict[str, str]:
    """{folio: estado} de lo que ya está cargado (para avisar, en la vista previa, qué folios se actualizan)."""
    return {p["id"]: p.get("est") or "" for p in _estado_datos(slug)["piezas"]}


# ------------------------------------------------------------------ datos de ejemplo (para ver la vista llena)
def demo_filas(slug: str, c: Dict[str, Any], agentes: List[str], hoy: dt.date) -> List[Dict[str, Any]]:
    """Seis meses de movimiento con estacionalidad (más trabajo en meses de cierre) y algunos pendientes viejos. Determinista por campaña."""
    rnd = random.Random(slug)
    ags = agentes or ["100001", "100002", "100003", "100004"]
    zonas = c.get("zonas") or [""]
    base = {5: 0.8, 6: 1.0, 7: 1.5, 8: 1.45, 9: 1.1, 10: 1.0, 11: 1.25, 12: 0.5}
    ini = (hoy.replace(day=1) - dt.timedelta(days=150)).replace(day=1)
    filas, dias = [], []
    n = 0
    d = ini
    while d <= hoy:
        if d.weekday() < 5:
            vol = max(2, int(rnd.gauss(38 * base.get(d.month, 1.0), 6)))
            for _ in range(vol):
                n += 1
                h = min(17, max(8, int(rnd.gauss(11.5, 2.4))))
                ll = dt.datetime(d.year, d.month, d.day, h, rnd.randrange(60))
                z = rnd.choice(zonas)
                procs = c.get("procesos") or [""]
                pr = rnd.choice(procs)
                demora = rnd.expovariate(1 / (6 if z == (zonas[0] if zonas else "") else 9)) * (1.8 if d.month in (7, 8) else 1.0) * (1 + procs.index(pr) * 0.6)
                abierto = (hoy - d).days < 3 and rnd.random() < 0.35 or rnd.random() < (0.02 if d.month in (7, 8) else 0.005)
                ci = None if abierto else ll + dt.timedelta(hours=demora, minutes=rnd.randrange(30))
                if ci and ci.date() > hoy:
                    ci = None
                filas.append({"id": f"{slug[:3].upper()}-{n:06d}", "ll": ll.isoformat(timespec="minutes"), "ci": ci.isoformat(timespec="minutes") if ci else None,
                              "est": "Resuelto" if ci else rnd.choice(["Pendiente", "Pendiente", "Pendiente", "Escalado"]), "zona": z if c.get("zonas_modo") != "no" else "", "ag": rnd.choice(ags),
                              "proc": pr if c.get("procesos_modo") == "si" else ""})
        d += dt.timedelta(days=1)
    if not c.get("horas"):
        por: Dict[Tuple[str, str], List[int]] = defaultdict(lambda: [0, 0])
        for x in filas:
            por[(x["ll"][:10], x["zona"])][0] += 1
            if x["ci"]:
                por[(x["ci"][:10], x["zona"])][1] += 1
        filas = [{"dia": k[0], "rec": v[0], "res": v[1], "pend": None, "zona": k[1]} for k, v in sorted(por.items())]
    return filas


def generar_demo(slug: str, c: Dict[str, Any], agentes: List[str], hoy: dt.date, autor: str) -> Dict[str, Any]:
    return cargar(slug, demo_filas(slug, c, agentes, hoy), "Datos de ejemplo", autor, demo=True)


def plantilla_con_datos(nombre: str, c: Dict[str, Any], equipo: Dict[str, str], filas: List[Dict[str, Any]], tope: int = 400) -> bytes:
    """El layout de la campaña ya lleno con piezas (para probar la carga recurrente sin capturar a mano). Solo con folio y horas."""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(plantilla_xlsx(nombre, c, equipo)))
    ws = wb["Layout"]
    if c.get("horas"):
        cols = columnas(c)
        for r, x in enumerate([f for f in filas if "id" in f][-tope:], start=2):
            ll, ci = _dt(x["ll"]), _dt(x["ci"])
            ws.cell(r, 1, x.get("ag") or None)
            ws.cell(r, 3, x["id"])
            ws.cell(r, 4, ll.date()); ws.cell(r, 5, ll.time())
            ws.cell(r, 6, ci.date() if ci else None); ws.cell(r, 7, ci.time() if ci else None)
            ws.cell(r, 8, x.get("est") or "Pendiente")
            if "Proceso" in cols:
                ws.cell(r, cols.index("Proceso") + 1, x.get("proc") or None)
            if "Zona" in cols:
                ws.cell(r, cols.index("Zona") + 1, x.get("zona") or None)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


# ------------------------------------------------------------------ cálculo de las vistas
def _dt(s: Optional[str]) -> Optional[dt.datetime]:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s) if "T" in s else dt.datetime.fromisoformat(s + "T00:00")
    except ValueError:
        return None


def dias_habiles(a: dt.date, b: dt.date) -> int:
    n, d = 0, a
    while d < b:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def _mes_de(s: str) -> str:
    return s[:7]


RANGOS = [("0-1 d", 0, 1), ("2-3 d", 2, 3), ("4-7 d", 4, 7), ("8-14 d", 8, 14), ("15+ d", 15, None)]
RANGOS_H = [("< 1 h", 0, 1), ("1-4 h", 1, 4), ("4-12 h", 4, 12), ("12-24 h", 12, 24), ("1 d o más", 24, None)]


def excede_sla(ll: dt.datetime, fin: dt.datetime, c: Dict[str, Any], proc: Optional[str] = None) -> bool:
    u, v = sla_de(c, proc)
    if u == "ninguno":
        return False
    if u == "dias_habiles":
        return dias_habiles(ll.date(), fin.date()) > v
    horas = (fin - ll).total_seconds() / 3600
    return horas > {"minutos": v / 60, "horas": v, "dias": v * 24, "semanas": v * 168}.get(u, v * 24)


def _edad_txt(h: float, unidad: str) -> str:
    if unidad == "minutos" and h < 3:
        return f"{int(h * 60)} min"
    return f"{int(h)} h" if unidad in ("minutos", "horas") and h < 72 else f"{int(h // 24)} d"


def capacidad_auto(piezas: List[Dict[str, Any]], hoy: dt.date) -> Dict[str, Any]:
    """Capacidad por agente y día, sin preguntarla: percentil 75 de las resueltas por agente en los últimos 30 días con actividad. Antes de 30 días solo avisa cuántos lleva."""
    por: Dict[Tuple[str, str], int] = defaultdict(int)
    for p in piezas:
        if p.get("ci") and p.get("ag") and p["ci"][:10] <= hoy.isoformat():
            por[(p["ag"], p["ci"][:10])] += 1
    dias = sorted({d for _, d in por})
    if len(dias) < 30:
        return {"listo": False, "dias": len(dias)}
    ult = set(dias[-30:])
    v = sorted(n for (_, d), n in por.items() if d in ult)
    return {"listo": True, "dias": 30, "valor": max(1, v[int(len(v) * 0.75) - 1])}


def resumen_carga(filas: List[Dict[str, Any]], c: Dict[str, Any], ya: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Cómo quedaría con lo que subieron (sin guardar): rango, totales, zonas y tiempo promedio."""
    if not filas:
        return {}
    if "id" in filas[0]:
        fechas = [x["ll"][:10] for x in filas]
        cerr = [x for x in filas if x["ci"]]
        dur = [(_dt(x["ci"]) - _dt(x["ll"])).total_seconds() / 3600 for x in cerr]
        out: Dict[str, Any] = {"nivel": "piezas", "desde": min(fechas), "hasta": max(fechas), "recibidos": len(filas), "resueltos": len(cerr), "abiertas": len(filas) - len(cerr)}
        if c.get("horas") and dur:
            out["promedio_h"] = round(sum(dur) / len(dur), 1)
        if ya:
            act = [x for x in {x["id"]: x for x in filas}.values() if x["id"] in ya]
            out["actualizan"] = len(act)                                                  # folios que ya estaban: se quedan con el estado de este archivo
            out["de_escalado"] = sum(1 for x in act if ya[x["id"]] == "Escalado" and x.get("est") != "Escalado")
            out["nuevos"] = len({x["id"] for x in filas}) - len(act)
        cerr_sla = [x for x in cerr if sla_de(c, x.get("proc"))[0] != "ninguno"]
        if hay_sla(c) and cerr_sla:
            out["dentro_sla"] = round(100 * sum(1 for x in cerr_sla if not excede_sla(_dt(x["ll"]), _dt(x["ci"]), c, x.get("proc"))) / len(cerr_sla))
    else:
        fechas = [x["dia"] for x in filas]
        out = {"nivel": "conteo", "desde": min(fechas), "hasta": max(fechas), "recibidos": sum(x["rec"] for x in filas), "resueltos": sum(x["res"] for x in filas)}
        out["abiertas"] = max(0, out["recibidos"] - out["resueltos"])
    zz: Dict[str, int] = defaultdict(int)
    for x in filas:
        zz[x.get("zona") or "—"] += 1
    out["zonas"] = [{"zona": k, "n": v} for k, v in sorted(zz.items())] if len(zz) > 1 or "—" not in zz else []
    return out


def resumen(slug: str, c: Dict[str, Any], mes: Optional[str], zona: Optional[str], hoy: dt.date) -> Dict[str, Any]:
    d = _estado_datos(slug)
    piezas = [p for p in d["piezas"] if not zona or p.get("zona") == zona]
    dias = [x for x in d["dias"] if not zona or x.get("zona") == zona]
    hay = bool(piezas or dias)
    nivel = "piezas" if piezas else ("conteo" if dias else None)
    meses = sorted({_mes_de(p["ll"]) for p in d["piezas"]} | {x["dia"][:7] for x in d["dias"]})
    if not hay and not (d["piezas"] or d["dias"]):
        return {"hay_datos": False, "nivel": None, "meses": [], "mes": None}
    mes = mes if mes in meses else (meses[-1] if meses else None)

    def por_dia(m: str) -> List[Dict[str, int]]:
        y, mm = int(m[:4]), int(m[5:])
        nd = (dt.date(y + (mm == 12), mm % 12 + 1, 1) - dt.timedelta(days=1)).day
        if m == hoy.isoformat()[:7]:
            nd = hoy.day                                                                  # el mes en curso solo llega hasta hoy
        rec, res = [0] * nd, [0] * nd
        if nivel == "piezas":
            for p in piezas:
                if p["ll"][:7] == m:
                    rec[int(p["ll"][8:10]) - 1] += 1
                if p["ci"] and p["ci"][:7] == m:
                    res[int(p["ci"][8:10]) - 1] += 1
        else:
            for x in dias:
                if x["dia"][:7] == m:
                    rec[int(x["dia"][8:10]) - 1] += x["rec"]
                    res[int(x["dia"][8:10]) - 1] += x["res"]
        return [{"d": i + 1, "rec": rec[i], "res": res[i]} for i in range(nd)]

    serie = {m: por_dia(m) for m in meses[-6:]}
    mensual = [{"mes": m, "rec": sum(x["rec"] for x in por_dia(m))} for m in meses[-12:]]
    out: Dict[str, Any] = {"hay_datos": True, "nivel": nivel, "meses": meses, "mes": mes, "por_dia": serie, "mensual": mensual, "zona": zona or ""}
    pm = por_dia(mes)
    rec_m, res_m = sum(x["rec"] for x in pm), sum(x["res"] for x in pm)
    out["tiles"] = {"recibidos": rec_m, "resueltos": res_m, "dias_con_actividad": sum(1 for x in pm if x["rec"])}
    if nivel == "piezas":
        del_mes = [p for p in piezas if p["ll"][:7] == mes]
        cerr = [p for p in del_mes if p["ci"]]
        mismo = sum(1 for p in cerr if p["ci"][:10] == p["ll"][:10])
        dur = sorted((_dt(p["ci"]) - _dt(p["ll"])).total_seconds() / 3600 for p in cerr if _dt(p["ci"]) and _dt(p["ll"]))
        out["tiles"].update({"resueltos_del_mes": len(cerr), "mismo_dia": mismo, "pendientes_mes": len(del_mes) - len(cerr)})
        if c.get("horas") and dur:
            out["tiempos"] = {"promedio_h": round(sum(dur) / len(dur), 1), "mediana_h": round(dur[len(dur) // 2], 1), "p90_h": round(dur[int(len(dur) * 0.9) - 1], 1)}
            hrs = [0] * 24
            for p in del_mes:
                hrs[int(p["ll"][11:13])] += 1
            out["horas_pico"] = hrs
        z: Dict[str, List[int]] = defaultdict(lambda: [0, 0, 0])
        a: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
        for p in del_mes:
            z[p.get("zona") or "—"][0] += 1
            a[p.get("ag") or "—"][0] += 1
            if p["ci"]:
                z[p.get("zona") or "—"][1] += 1
                a[p.get("ag") or "—"][1] += 1
        out["por_zona"] = [{"zona": k, "rec": v[0], "res": v[1]} for k, v in sorted(z.items())]
        cap = capacidad_auto(d["piezas"], hoy)
        out["capacidad"] = cap
        dact = max(1, out["tiles"]["dias_con_actividad"])
        out["por_agente"] = sorted(({"ag": k, "rec": v[0], "res": v[1], "util": round(v[1] / dact / cap["valor"] * 100) if cap.get("listo") else None} for k, v in a.items()), key=lambda x: -x["rec"])[:15]
        cerr_sla = [p for p in cerr if sla_de(c, p.get("proc"))[0] != "ninguno"]                  # lo que no tiene SLA no cuenta ni a favor ni en contra
        if hay_sla(c) and cerr_sla:
            ok_n = sum(1 for p in cerr_sla if not excede_sla(_dt(p["ll"]), _dt(p["ci"]), c, p.get("proc")))
            out["tiles"]["dentro_sla"] = round(100 * ok_n / len(cerr_sla))
            meta = c.get("sla_meta") or 90
            zk: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
            pk: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
            for p in cerr_sla:
                ok1 = 0 if excede_sla(_dt(p["ll"]), _dt(p["ci"]), c, p.get("proc")) else 1
                zk[p.get("zona") or "—"][1] += 1
                zk[p.get("zona") or "—"][0] += ok1
                pk[p.get("proc") or "—"][1] += 1
                pk[p.get("proc") or "—"][0] += ok1
            fila = lambda k, v, campo: {campo: k, "valor": round(100 * v[0] / v[1]), "dentro": v[0], "total": v[1], "cumple": round(100 * v[0] / v[1]) >= meta}            # noqa: E731
            por_zona = [fila(k, v, "zona") for k, v in sorted(zk.items())] if len(zk) > 1 or "—" not in zk else []
            por_proceso = [dict(fila(k, v, "proceso"), sla=sla_texto(c, k)) for k, v in sorted(pk.items())] if c.get("procesos_modo") == "si" else []
            out["kpi_sla"] = {"valor": out["tiles"]["dentro_sla"], "meta": meta, "cumple": out["tiles"]["dentro_sla"] >= meta, "texto": sla_resumen_texto(c), "dentro": ok_n, "total": len(cerr_sla), "mes": mes,
                              "por_zona": por_zona, "por_proceso": por_proceso}
        ab = [p for p in piezas if not p["ci"] and p["ll"][:10] <= hoy.isoformat()]
        unidades = {sla_de(c, x)[0] for x in (c.get("procesos") if c.get("procesos_modo") == "si" else [None])}
        en_horas = unidades <= {"minutos", "horas", "ninguno"} and unidades != {"ninguno"}
        rangos = RANGOS_H if en_horas else RANGOS
        buck = [0] * len(rangos)
        ahora = dt.datetime.combine(hoy, dt.time(23, 59))
        lista, fuera, zp = [], 0, defaultdict(int)
        for p in ab:
            ll = _dt(p["ll"])
            h_edad = (ahora - ll).total_seconds() / 3600
            medida = h_edad if en_horas else (hoy - ll.date()).days
            for i, (_, lo, hi) in enumerate(rangos):
                if medida >= lo and (hi is None or medida < hi if en_horas else hi is None or medida <= hi):
                    buck[i] += 1
                    break
            f = excede_sla(ll, ahora, c, p.get("proc")) and p.get("est") != "Escalado"
            fuera += 1 if f else 0
            zp[p.get("zona") or "—"] += 1
            lista.append({"id": p["id"], "ll": p["ll"][:10], "h": h_edad, "edad": _edad_txt(h_edad, "horas" if en_horas else "dias"), "est": p.get("est") or "", "zona": p.get("zona") or "", "ag": p.get("ag") or "", "fuera": f})
        lista.sort(key=lambda x: -x["h"])
        for x in lista:
            x.pop("h")
        out["pendientes"] = {"total": len(ab), "fuera_sla": fuera, "sla_texto": sla_resumen_texto(c), "antiguedad": [{"r": r[0], "n": buck[i]} for i, r in enumerate(rangos)],
                             "por_zona": [{"zona": k, "n": v} for k, v in sorted(zp.items())], "lista": lista[:15],
                             "del_mes": sum(1 for p in ab if p["ll"][:7] == mes), "arrastrados": sum(1 for p in ab if p["ll"][:7] != mes)}
    else:
        z2: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
        for x in dias:
            if x["dia"][:7] == mes:
                z2[x.get("zona") or "—"][0] += x["rec"]
                z2[x.get("zona") or "—"][1] += x["res"]
        out["por_zona"] = [{"zona": k, "rec": v[0], "res": v[1]} for k, v in sorted(z2.items())]
        ultimo = max((x for x in dias), key=lambda x: x["dia"], default=None)
        saldo = sum(x["rec"] - x["res"] for x in dias)
        out["pendientes"] = {"total": max(0, saldo), "nivel_conteo": True, "ultimo_dia": ultimo["dia"] if ultimo else None}
        out["tiles"]["pendientes_mes"] = max(0, rec_m - res_m)
    cal = [p for p in (cerr if nivel == "piezas" else []) if p.get("cal") is not None]                    # calidad evaluada por pieza (opcional; todavía sin pregunta en el cuestionario ni columna en el layout)
    if cal:
        meta_c = c.get("calidad_meta") or 90
        vc = round(sum(p["cal"] for p in cal) / len(cal), 1)
        por: Dict[str, List[float]] = defaultdict(list)
        for p in cal:
            por[p.get("proc") or "—"].append(p["cal"])
        out["kpi_calidad"] = {"valor": vc, "meta": meta_c, "cumple": vc >= meta_c, "n": len(cal), "mes": mes,
                              "por_proceso": [{"proceso": k, "valor": round(sum(v) / len(v), 1), "n": len(v), "cumple": sum(v) / len(v) >= meta_c} for k, v in sorted(por.items()) if k != "—" or len(por) > 1]}
    else:
        out["kpi_calidad"] = None
    out["kpi_atencion"] = None
    if nivel == "piezas" and del_mes:                                                                # lo recibido en el mes contra lo ya resuelto, por proceso (40 de 40, 40 de 40, 20 de 20 = 100 %)
        rec_p: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
        for p in del_mes:
            rec_p[p.get("proc") or "—"][0] += 1
            rec_p[p.get("proc") or "—"][1] += 1 if p["ci"] else 0
        meta_a = c.get("atencion_meta") or 100
        tr, ts = len(del_mes), sum(1 for p in del_mes if p["ci"])
        va = round(ts / tr * 100)
        out["kpi_atencion"] = {"valor": va, "meta": meta_a, "cumple": va >= meta_a, "resueltos": ts, "recibidos": tr, "mes": mes,
                               "por_proceso": [{"proceso": k, "valor": round(v[1] / v[0] * 100), "resueltos": v[1], "recibidos": v[0], "cumple": round(v[1] / v[0] * 100) >= meta_a}
                                               for k, v in sorted(rec_p.items()) if k != "—" or len(rec_p) > 1]}
    if "kpi_sla" not in out:
        out["kpi_sla"] = None
        out["kpi_sla_motivo"] = ("Esta campaña no tiene SLA." if not hay_sla(c) else
                                 "Para medir el SLA se necesitan fecha y hora de llegada y de término de cada pieza." if not (c.get("horas") and nivel == "piezas") else
                                 "Todavía no hay piezas resueltas en este mes.")
    out.setdefault("capacidad", {"listo": False, "dias": 0, "sin_agente": True})
    return out


# ------------------------------------------------------------------ mismo formato que Conekta (Producción y Pendientes)
MESES_TXT = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
_IDX = {"Fecha de Recepción": 0, "Fecha de Cierre": 1, "Estatus del Ticket": 2, "Nombre del Agente": 3, "Tipo de Agente (auto)": 4, "Subcategoría de Cierre": 5,
        "SLA Esperado (auto)": 6, "Folio de Ticket (Conekta)": 7, "Categoría (auto)": 8, "Motivo de espera": 9}


def _seguimiento(rows: List[List[Any]], corte: dt.date, c: Dict[str, Any], PL: Any) -> Dict[str, Any]:
    """Seguimiento de pendientes con la misma forma que el de Conekta, pero con el SLA de esta campaña (minutos, horas, días o semanas)."""
    ahora = dt.datetime.combine(corte, dt.time(23, 59))
    por: Dict[str, Dict[str, Any]] = {}
    tot = esp = esc = fuera = 0
    viejo = 0
    antig = {k: 0 for k, _, _ in PL.RANGOS_ANTIGUEDAD}
    for r in rows:
        if not PL.es_abierto_al_corte(r, _IDX, corte):
            continue
        ll = r[0]
        dias = PL.dias_habiles(ll.date(), corte)
        est = r[2]
        f = excede_sla(ll, ahora, c, r[5]) and est != "Escalado"
        a = por.setdefault(r[3], {"nombre": r[3], "tipo": r[4], "total": 0, "en_espera": 0, "escalado": 0, "mas_antiguo_dias": 0, "fuera_sla": 0, "posible_olvido": 0})
        a["total"] += 1
        a["en_espera"] += 1 if est == "En Espera" else 0
        a["escalado"] += 1 if est == "Escalado" else 0
        a["fuera_sla"] += 1 if f else 0
        a["mas_antiguo_dias"] = max(a["mas_antiguo_dias"], dias)
        tot += 1
        esp += 1 if est == "En Espera" else 0
        esc += 1 if est == "Escalado" else 0
        fuera += 1 if f else 0
        viejo = max(viejo, dias)
        for k, lo, hi in PL.RANGOS_ANTIGUEDAD:
            if dias >= lo and (hi is None or dias <= hi):
                antig[k] += 1
    agentes = sorted(por.values(), key=lambda a: (-a["total"], -a["mas_antiguo_dias"], a["nombre"]))
    return {"corte": corte.isoformat(), "tendencia": None, "con_sla": tot - esc, "por_vencer": 0, "por_motivo": {}, "por_subcategoria": [], "espera_externa": 0, "total": tot,
            "en_espera": esp, "escalado": esc, "mas_antiguo_dias": viejo, "fuera_sla": fuera, "posible_olvido": 0, "resuelto_sin_cierre": 0, "estatus_inconsistente": 0,
            "antiguedad": antig, "por_agente": agentes}


def periodo(slug: str, c: Dict[str, Any], zona: Optional[str], hoy: dt.date, nombres: Optional[Dict[str, str]] = None, mes: Optional[str] = None,
            dia: Optional[int] = None, proceso: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Datos de la campaña con la MISMA forma que los de Conekta, para el periodo elegido en el selector Día / Mes / Año (un mes, o un día de ese mes), calculados con las
    mismas funciones de app.data.pipeline. Además trae los meses y días con datos (para armar el selector) y los tickets por día de cada mes (para la gráfica comparativa).
    Solo con piezas (folio); con conteo diario no hay agente ni antigüedad."""
    from app.data import pipeline as PL

    nombres = nombres or {}
    d = _estado_datos(slug)
    piezas = [p for p in d["piezas"] if (not zona or p.get("zona") == zona) and (not proceso or p.get("proc") == proceso)]
    if not piezas:
        return None
    dim = (lambda p: p.get("zona") or "—") if c.get("zonas_modo") != "no" else (lambda p: p.get("proc") or "—")                   # lo que hace las veces del «tipo de agente» de Conekta
    cuenta: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for p in piezas:
        cuenta[p.get("ag") or ""][dim(p)] += 1
    principal = {ag: max(z.items(), key=lambda kv: kv[1])[0] for ag, z in cuenta.items()}               # zona (o proceso) principal de cada agente: la que más trabaja
    rows = []
    for p in piezas:
        ag = p.get("ag") or ""
        rows.append([_dt(p["ll"]), _dt(p["ci"]), p.get("est") or "Pendiente", nombres.get(ag) or ag or "Sin asignar",
                     principal.get(ag) or dim(p), p.get("proc") or None, None, p["id"], None, None])
    cap = capacidad_auto(d["piezas"], hoy)
    todos = sorted({p["ll"][:7] for p in d["piezas"]})
    meses = sorted({p["ll"][:7] for p in piezas})
    mes = mes if mes in meses else meses[-1]
    y, mm = int(mes[:4]), int(mes[5:])
    dias_mes = sorted({int(p["ll"][8:10]) for p in piezas if p["ll"][:7] == mes})
    dia = dia if dia in dias_mes else None
    fin_mes = dt.date(y + (mm == 12), mm % 12 + 1, 1) - dt.timedelta(days=1)

    def construir(corte: dt.date, filtro: Any, etiqueta: str) -> Dict[str, Any]:
        prod = PL.build_produccion_period(rows, _IDX, filtro, cap_start=None, cap_end=corte, agentes_baja=None)
        for a in prod["agentes"]:                                                                       # la capacidad no se pregunta: sale de 30 días de actividad
            a["cap_teorica"] = cap["valor"] if cap.get("listo") else None
            a["util"] = round(a["tickets_dia"] / cap["valor"] * 100) if cap.get("listo") else None
        por_tipo: Dict[str, List[int]] = defaultdict(list)
        for a in prod["agentes"]:
            if a["util"] is not None:
                por_tipo[a["tipo"]].append(a["util"])
        prod["split"] = {t: (round(sum(v) / len(v)) if v else None) for t, v in {a["tipo"]: por_tipo.get(a["tipo"], []) for a in prod["agentes"]}.items()}
        prod["cap_estimada"] = cap
        out_p = {"tipo": "dia" if dia else "mes", "label": etiqueta, "corte": corte.isoformat(), "produccion": prod,
                "pendientes": PL.pendientes_snapshot(rows, _IDX, corte, mm, y), "seguimiento": _seguimiento(rows, corte, c, PL),
                "tickets_por_dia": PL.build_tickets_por_dia_mes(rows, _IDX, y, mm, min(fin_mes, hoy))}
        if c.get("procesos_modo") == "si":                                                              # cuánto se trabajó de cada proceso y quién lo trabajó (los agentes pueden hacer de todo)
            en_per = [p for p in piezas if filtro(_dt(p["ll"]).date())]
            pr: Dict[str, List[int]] = {x: [0, 0] for x in c.get("procesos") or []}
            ap: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
            for p in en_per:
                k = p.get("proc") or "—"
                pr.setdefault(k, [0, 0])[0] += 1
                pr[k][1] += 1 if p.get("ci") else 0
                ap[nombres.get(p.get("ag") or "") or p.get("ag") or "Sin asignar"][k] += 1
            out_p["por_proceso"] = [{"proceso": k, "recibidos": v[0], "resueltos": v[1], "pendientes": v[0] - v[1]} for k, v in pr.items()]
            out_p["agente_proceso"] = {"procesos": list(pr), "agentes": sorted(({"nombre": a, "n": dict(n), "total": sum(n.values())} for a, n in ap.items()), key=lambda x: -x["total"])}
        return out_p

    if dia:
        f = dt.date(y, mm, dia)
        periodo_sel = construir(f, lambda dd, f=f: dd == f, f"{dia} de {MESES_TXT[mm - 1]} de {y}")
    else:
        periodo_sel = construir(min(fin_mes, hoy), lambda dd: dd.year == y and dd.month == mm, f"{MESES_TXT[mm - 1].capitalize()} de {y}")
    daily: Dict[str, Any] = {}
    for m in meses[-12:]:
        yy, m2 = int(m[:4]), int(m[5:])
        fin = dt.date(yy + (m2 == 12), m2 % 12 + 1, 1) - dt.timedelta(days=1)
        daily[m] = {"tipo": "mes", "label": f"{MESES_TXT[m2 - 1].capitalize()} de {yy}", "tickets_por_dia": PL.build_tickets_por_dia_mes(rows, _IDX, yy, m2, min(fin, hoy))}
        if c.get("procesos_modo") == "si" and c.get("procesos") and not proceso:                      # una serie por proceso para la gráfica de llegadas (selector «Proceso»)
            daily[m]["por_fase"] = {pr: PL.build_tickets_por_dia_mes([r for r in rows if r[5] == pr], _IDX, yy, m2, min(fin, hoy)) for pr in c["procesos"]}
    return {"period": periodo_sel, "daily": {"periods": daily}, "meses": meses, "dias": dias_mes, "mes": mes, "dia": dia, "todos_los_meses": todos, "capacidad": cap, "sla_texto": sla_resumen_texto(c)}


# ------------------------------------------------------------------ Excel de pendientes (el mismo que baja Conekta, para cualquier campaña)
def pendientes_xlsx(slug: str, nombre: str, c: Dict[str, Any], hoy: dt.date, nombres: Optional[Dict[str, str]] = None, mes: Optional[str] = None, dia: Optional[int] = None,
                    zona: Optional[str] = None, proceso: Optional[str] = None) -> Tuple[bytes, str]:
    """Pendientes (Pendiente y Escalado) al corte del periodo que se está viendo, uno por fila, con su antigüedad y si van fuera de SLA. Devuelve (archivo, nombre sugerido)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from app.xlsx_seguro import proteger_libro

    nombres = nombres or {}
    d = _estado_datos(slug)
    piezas = [p for p in d["piezas"] if (not zona or p.get("zona") == zona) and (not proceso or p.get("proc") == proceso)]
    meses = sorted({p["ll"][:7] for p in piezas})
    mes = mes if mes in meses else (meses[-1] if meses else hoy.isoformat()[:7])
    y, mm = int(mes[:4]), int(mes[5:])
    fin = dt.date(y + (mm == 12), mm % 12 + 1, 1) - dt.timedelta(days=1)
    corte = dt.date(y, mm, dia) if dia else min(fin, hoy)
    ahora = dt.datetime.combine(corte, dt.time(23, 59))
    filas = []
    for p in piezas:
        ll = _dt(p["ll"])
        ci = _dt(p["ci"])
        if ll.date() > corte or (ci and ci.date() <= corte):
            continue
        sla = sla_texto(c, p.get("proc")) or "Sin SLA"
        f = excede_sla(ll, ahora, c, p.get("proc")) and p.get("est") != "Escalado"
        filas.append({"id": p["id"], "ll": ll, "est": p.get("est") or "Pendiente", "proc": p.get("proc") or "", "zona": p.get("zona") or "", "emp": p.get("ag") or "",
                      "ag": nombres.get(p.get("ag") or "") or "", "dias": dias_habiles(ll.date(), corte), "sla": sla, "fuera": "Sí" if f else "No"})
    filas.sort(key=lambda x: (x["fuera"] != "Sí", -x["dias"], x["id"]))
    cols = [_col_folio(c), "Fecha de llegada", "Hora de llegada", "Estado"] + (["Proceso"] if c.get("procesos_modo") == "si" else []) + (["Zona"] if c.get("zonas_modo") != "no" else []) + \
        ["No. de Empleado", "Agente", "Antigüedad (días hábiles)", "SLA", "Fuera de SLA"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Pendientes"
    ws.append(cols)
    cab = PatternFill("solid", fgColor="F3E3DC")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = cab
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for x in filas:
        ws.append([x["id"], x["ll"].date(), x["ll"].time(), x["est"]] + ([x["proc"]] if c.get("procesos_modo") == "si" else []) + ([x["zona"]] if c.get("zonas_modo") != "no" else []) +
                  [x["emp"], x["ag"], x["dias"], x["sla"], x["fuera"]])
    k_fuera = cols.index("Fuera de SLA")
    for row in ws.iter_rows(min_row=2):
        row[1].number_format = "dd/mm/yyyy"
        row[2].number_format = "hh:mm"
        if row[k_fuera].value == "Sí":
            row[k_fuera].font = Font(bold=True, color="C0392B")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for i, h in enumerate(cols, start=1):
        ws.column_dimensions[get_column_letter(i)].width = min(max(12, len(str(h)) + 2), 40)
    rs = wb.create_sheet("Resumen")
    esc = sum(1 for x in filas if x["est"] == "Escalado")
    fuera = sum(1 for x in filas if x["fuera"] == "Sí")
    rs.append([f"{c['unidad_p']} pendientes de {nombre}"])
    rs["A1"].font = Font(bold=True, size=14)
    rs.append(["Corte", corte.strftime("%d/%m/%Y")])
    rs.append(["Generado", dt.datetime.now().strftime("%d/%m/%Y %H:%M")])
    if c.get("zonas_modo") != "no":
        rs.append(["Zona", zona or "Todas"])
    if proceso:
        rs.append(["Proceso", proceso])
    rs.append([])
    rs.append(["Pendientes", len(filas)])
    rs.append(["Escalados (ya están en otras áreas)", esc])
    rs.append(["En seguimiento (a cargo del equipo)", len(filas) - esc])
    rs.append(["Fuera de SLA", fuera])
    rs.append([])
    rs.append(["Fuera de SLA = en gestión del equipo, sin escalar a otra área, y con más tiempo del SLA de su " + ("proceso." if c.get("procesos_modo") == "si" else "campaña.") + " Antigüedad en días hábiles (lunes a viernes) hasta el corte."])
    rs.append([])
    rs.append(["Agente", "Pendientes", "Fuera de SLA"])
    for cell in rs[rs.max_row]:
        cell.font = Font(bold=True)
        cell.fill = cab
    por: Dict[str, List[int]] = {}
    for x in filas:
        a = por.setdefault(x["ag"] or x["emp"] or "Sin asignar", [0, 0])
        a[0] += 1
        a[1] += 1 if x["fuera"] == "Sí" else 0
    for ag, (t, fu) in sorted(por.items(), key=lambda kv: (-kv[1][0], kv[0])):
        rs.append([ag, t, fu])
    if c.get("zonas_modo") != "no":
        rs.append([])
        rs.append(["Zona", "Pendientes", "Fuera de SLA"])
        for cell in rs[rs.max_row]:
            cell.font = Font(bold=True)
            cell.fill = cab
        pz: Dict[str, List[int]] = {}
        for x in filas:
            a = pz.setdefault(x["zona"] or "Sin zona", [0, 0])
            a[0] += 1
            a[1] += 1 if x["fuera"] == "Sí" else 0
        for z, (t, fu) in sorted(pz.items()):
            rs.append([z, t, fu])
    rs.column_dimensions["A"].width = 46
    rs.column_dimensions["B"].width = 14
    rs.column_dimensions["C"].width = 14
    proteger_libro(wb)
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue(), f"Pendientes_{re.sub(r'[^A-Za-z0-9]+', '_', _sin_acentos_ascii(nombre)).strip('_')}{('_' + zona) if zona else ''}_{corte.isoformat()}.xlsx"
