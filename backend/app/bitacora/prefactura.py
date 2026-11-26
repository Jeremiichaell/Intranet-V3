"""Lector de la prefactura de la campaña (Excel .xlsx). Parche 18.21.

Recibe el archivo tal como llega de Finanzas y devuelve lo que leyó (mes, ID, horas y tarifa por perfil, subtotal / IVA / total)
más una lista de avisos. NO guarda nada: quien captura revisa y confirma en el dash. Siempre es un Excel; no se leen PDF ni imágenes.

Estructura que entiende (la de «Pre-Factura Octubre 2026»):
  - Hoja principal «Pre_Factura …»: «Factura Correspondiente a <Mes> <Año>» (mes), un número 00-00-00 en las primeras filas (ID de la
    prefactura) y una tabla cuyo encabezado dice «Concepto». La columna Concepto se repite entre perfiles: el perfil se reconoce por el
    texto de la Descripción (BILINGÜE, ESPAÑOL, TECH CHAMPS, CRÉDITO). Las horas vienen como duración de Excel; se elige la lectura que
    cuadra con el importe del archivo.
  - Hoja «Detalle hrs Customer» (opcional): totales por perfil para cruzar, centro de costos, inicio y fin del periodo.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import unicodedata
import warnings
from typing import Any, Dict, List, Optional

MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
         "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
PERFIL_POR_TEXTO = [(re.compile(r"BILING", re.I), "Experts Bilingüe"), (re.compile(r"ESPA[ÑN]OL", re.I), "Experts"),
                    (re.compile(r"TECH\s*CHAMPS", re.I), "Tech Champs"), (re.compile(r"CR[ÉE]DITO", re.I), "Crédito")]
MAX_BYTES = 8 * 1024 * 1024


def _norm(v: Any) -> str:
    return re.sub(r"\s+", " ", "" if v is None else str(v)).strip()


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _r2(x: float) -> float:
    return round(x + 0.0, 2)


def _sin_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _horas(v: Any, tarifa: float, importe: Optional[float]) -> float:
    """Horas de la celda. Excel guarda las horas como duración (días): openpyxl las entrega como timedelta; si llegan como número se elige la
    lectura (días × 24 o directo) que cuadra con el importe del archivo."""
    if v is None:
        return 0.0
    if isinstance(v, dt.timedelta):
        return _r2(v.total_seconds() / 3600.0)
    if isinstance(v, dt.time):
        return _r2(v.hour + v.minute / 60.0 + v.second / 3600.0)
    if not _num(v):
        return 0.0
    h_dias, h_dir = _r2(v * 24), _r2(v)
    if importe is not None and importe > 0:
        ok_dias, ok_dir = abs(h_dias * tarifa - importe) < 1, abs(h_dir * tarifa - importe) < 1
        if not ok_dias and ok_dir:
            return h_dir
        return h_dias
    if v > 60 and abs(v - round(v)) < 1e-9 and v < 1000:                       # un entero grande sin importe: ya son horas
        return h_dir
    return h_dias


def leer(contenido: bytes, nombre_archivo: str = "") -> Dict[str, Any]:
    """Lee la prefactura. Siempre regresa un dict con ok (bool), avisos y lo leído; nunca lanza por un archivo malo."""
    out: Dict[str, Any] = {"archivo": nombre_archivo, "ok": False, "mes": None, "periodo_txt": None, "id": None, "filas": [], "subtotal": None, "iva": None,
                           "total": None, "centro_detalle": None, "inicio": None, "fin": None, "cruce": False, "suma_todos": None, "avisos": [], "notas": []}

    def aviso(nivel: str, txt: str) -> None:
        out["avisos"].append({"nivel": nivel, "txt": txt})

    if not contenido or len(contenido) > MAX_BYTES:
        aviso("err", "El archivo está vacío o es demasiado grande.")
        return out
    if contenido[:2] != b"PK":                                                  # un .xlsx es un zip; un PDF o una imagen no lo son
        aviso("err", "Ese archivo no es un Excel (.xlsx). La prefactura se sube siempre en Excel.")
        return out
    import openpyxl
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = openpyxl.load_workbook(io.BytesIO(contenido), data_only=True)
    except Exception:                                                           # noqa: BLE001
        aviso("err", "No pude abrir el archivo como Excel.")
        return out
    nm = next((n for n in wb.sheetnames if re.search(r"pre.?factura", n, re.I)), wb.sheetnames[0])
    ws = wb[nm]
    if not ws.max_row or ws.max_row < 2:
        aviso("err", "La hoja principal está vacía.")
        return out
    top = min(ws.max_row, 400)
    cell = lambda r, c: ws.cell(row=r, column=c).value                           # noqa: E731
    maxc = min(ws.max_column or 1, 30)

    # 1) mes, ID y encabezado de la tabla
    hdr = -1
    for r in range(1, top + 1):
        for c in range(1, maxc + 1):
            v = cell(r, c)
            if v is None:
                continue
            t = _norm(v)
            m = re.search(r"correspondiente\s+a\s+([A-Za-zÁÉÍÓÚáéíóú]+)\s+(?:de\s+)?(\d{4})", t, re.I)
            if m and not out["mes"]:
                mn = MESES.get(_sin_acentos(m.group(1).lower()))
                if mn:
                    out["mes"] = f"{m.group(2)}-{mn:02d}"
                    out["periodo_txt"] = t
            if not out["id"] and r < 12 and re.fullmatch(r"\d{2}-\d{2}-\d{2}", t):
                out["id"] = t
            if hdr < 0 and re.fullmatch(r"concepto", t, re.I):
                hdr = r
    if not out["mes"]:
        aviso("warn", "No encontré el mes de la factura («Factura Correspondiente a …»). Confírmalo tú.")
    if not out["id"]:
        aviso("warn", "No encontré el número de prefactura (formato 00-00-00) en el encabezado.")
    if hdr < 0:
        aviso("err", "No encontré la tabla de renglones (encabezado «Concepto»).")
        return out

    # 2) renglones: columnas por encabezado
    col: Dict[str, int] = {}
    for c in range(1, maxc + 1):
        h = cell(hdr, c)
        if h is None:
            continue
        ht = _norm(h).lower()
        if ht.startswith("descripci"):
            col["desc"] = c
        elif "precio unitario" in ht:
            col["tarifa"] = c
        elif ht.startswith("horas"):
            col["horas"] = c
        elif "importe" in ht:
            col["imp"] = c
    if not all(k in col for k in ("desc", "tarifa", "horas")):
        aviso("err", "Faltan columnas esperadas (Descripción, Precio Unitario, Horas).")
        return out
    vacios, numeros_abajo = 0, []
    r = hdr + 1
    while r <= top and vacios < 12:
        desc = _norm(cell(r, col["desc"]))
        tf = cell(r, col["tarifa"])
        im = cell(r, col["imp"]) if "imp" in col else None
        if desc and _num(tf):
            vacios = 0
            perfil = next((p for rx, p in PERFIL_POR_TEXTO if rx.search(desc)), None)
            imp = float(im) if _num(im) else None
            horas = _horas(cell(r, col["horas"]), float(tf), imp)
            out["filas"].append({"fila": r, "perfil": perfil, "desc": desc, "tarifa": float(tf), "horas": horas, "importe_archivo": imp})
        else:
            vals = [cell(r, c) for c in range(1, maxc + 1) if _num(cell(r, c))]
            if vals:
                vacios = 0
                numeros_abajo.append(float(vals[-1]))
            else:
                vacios += 1
        r += 1
    if not out["filas"]:
        aviso("err", "No encontré renglones con tarifa y horas.")
        return out
    for f in out["filas"]:
        if not f["perfil"]:
            aviso("warn", f"No reconocí el perfil del renglón {f['fila']}: «{f['desc'][:70]}…». Confírmalo.")

    # 3) subtotal / IVA / total: tres números sueltos debajo de la tabla (IVA = 16 % y total = subtotal + IVA)
    for i in range(len(numeros_abajo) - 2):
        s, iv, to = numeros_abajo[i], numeros_abajo[i + 1], numeros_abajo[i + 2]
        if abs(iv - s * 0.16) < 1 and abs(to - (s + iv)) < 1:
            out["subtotal"], out["iva"], out["total"] = _r2(s), _r2(iv), _r2(to)
            break
    if out["subtotal"] is None:
        aviso("warn", "No pude identificar el subtotal, IVA y total del archivo; se calcularán con las horas y tarifas.")

    # 4) hoja de respaldo: totales por perfil, centro de costos y periodo
    nd = next((n for n in wb.sheetnames if re.search(r"detalle", n, re.I)), None)
    if nd:
        w2 = wb[nd]
        tot: List[float] = []
        for rr in range(1, min(w2.max_row or 1, 120) + 1):
            la, lb = _norm(w2.cell(row=rr, column=1).value), w2.cell(row=rr, column=2).value
            if re.fullmatch(r"centro de costos", la, re.I) and lb is not None:
                out["centro_detalle"] = _norm(lb)
            if re.fullmatch(r"inicio", la, re.I) and isinstance(lb, (dt.datetime, dt.date)):
                out["inicio"] = lb.date().isoformat() if isinstance(lb, dt.datetime) else lb.isoformat()
            if re.fullmatch(r"fin", la, re.I) and isinstance(lb, (dt.datetime, dt.date)):
                out["fin"] = lb.date().isoformat() if isinstance(lb, dt.datetime) else lb.isoformat()
            if re.fullmatch(r"horas totales", la, re.I):
                cv = w2.cell(row=rr, column=3).value
                if isinstance(cv, dt.timedelta):
                    tot.append(_r2(cv.total_seconds() / 3600.0))
                elif _num(cv):
                    tot.append(_r2(cv * 24))
        con_horas = [f for f in out["filas"] if f["perfil"] != "Crédito"]
        if tot and len(tot) == len(con_horas):
            for f, t in zip(con_horas, tot):
                f["horas_detalle"] = t
                if abs(t - f["horas"]) > 0.01:
                    aviso("warn", f"{f['perfil']}: el renglón dice {f['horas']:g} h y la hoja «Detalle hrs Customer» suma {t:g} h.")
            out["cruce"] = True
        else:
            out["notas"].append("No pude cruzar los totales con la hoja de detalle (estructura distinta).")
    else:
        out["notas"].append("El archivo no trae la hoja «Detalle hrs Customer»: no se pudieron cruzar las horas.")

    # 5) comprobaciones de importe
    suma = 0.0
    for f in out["filas"]:
        f["importe_calc"] = _r2(f["horas"] * f["tarifa"])
        suma += f["importe_calc"]
        if f["importe_archivo"] is not None and abs(f["importe_archivo"] - f["importe_calc"]) > 1:
            aviso("warn", f"{f['perfil'] or 'Renglón ' + str(f['fila'])}: el importe del archivo (${f['importe_archivo']:,.2f}) no coincide con horas × tarifa (${f['importe_calc']:,.2f}).")
    out["suma_todos"] = _r2(suma)
    if out["subtotal"] is not None and abs(out["subtotal"] - suma) > 1:
        aviso("warn", f"El subtotal del archivo (${out['subtotal']:,.2f}) no es la suma de todos los renglones (${suma:,.2f}). Revisa si la suma del archivo deja fuera algún perfil (por ejemplo Crédito).")
    out["ok"] = True
    return out
