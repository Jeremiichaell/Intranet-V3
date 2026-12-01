#!/usr/bin/env python3
"""Convierte la hoja «Tickets Diarios» de la bitácora al layout de Conekta (parche 18.29), sin tocar el resto del libro.

Uso:  python3 backend/tools/convertir_tickets_layout.py ENTRADA.xlsx SALIDA.xlsx [--cierre FILA=AAAA-MM-DD ...] [--recepcion FILA=AAAA-MM-DD ...]
      (--cierre / --recepcion corrigen la Fecha de Cierre o de Recepción de una fila de la hoja de origen mal escrita; se pueden repetir)

Layout nuevo (A..Q):
  Estatus | ID | Fecha Asignacion | Agente | Fecha inicio | Fecha Primer contacto | Fecha Fin |
  Hora de asignacion | Fecha de cierre | Hora de cierre | Tipificacion | 1er contacto en segundos | Respuesta final minutos |
  Tipo de Agente (auto) | Categoría (auto) | SLA Esperado (auto) | Notas

Las columnas calculadas llevan fórmula (y el valor ya calculado guardado, para que cualquier lector las vea sin abrir Excel):
  Hora de asignacion = hora de «Fecha inicio»          Fecha de cierre / Hora de cierre = de «Fecha Fin»
  1er contacto en segundos = (Primer contacto - inicio) en segundos
  Respuesta final minutos  = (Fin - Primer contacto) en minutos

Cómo se llenan los ~4,600 tickets que ya existían (sin dato de «Primer contacto»):
  ID = Folio de Ticket (Conekta) · Fecha inicio = Fecha + Hora de Recepción · Fecha Asignacion = Fecha de Llegada (o la de Recepción) ·
  Fecha Fin = Fecha + Hora de Cierre · Tipificacion = Subcategoría de Cierre. Nada se borra: el ID de Ticket y la llegada anteriores
  pasan a Notas cuando traían dato.

Se edita el XML solo de esa hoja (no se re-guarda el libro con openpyxl), así que gráficas, formatos y las demás hojas quedan intactos.
"""
from __future__ import annotations

import datetime as dt
import re
import sys
import zipfile
from xml.sax.saxutils import escape

import openpyxl
from openpyxl.utils.datetime import to_excel

HOJA = "Tickets Diarios"
HEAD = ["Estatus", "ID", "Fecha Asignacion", "Agente", "Fecha inicio", "Fecha Primer contacto", "Fecha Fin", "Hora de asignacion", "Fecha de cierre",
        "Hora de cierre", "Tipificacion", "1er contacto en segundos", "Respuesta final minutos", "Tipo de Agente (auto)", "Categoría (auto)",
        "SLA Esperado (auto)", "Notas"]
COL = "ABCDEFGHIJKLMNOPQ"
FMT_DT = 171                                   # dd/mm/yyyy hh:mm (numFmt nuevo)
ESTILOS_LIBRO = {"head": 7, "txt": 38, "fecha": 39, "auto": 41}   # estilos que ya trae la bitácora real (si el libro es otro y no existen, se usa el 0)
NUEVOS = {}                                    # nombre -> índice de xf, se llena al parchar styles.xml


def _col(c):
    return COL[c]


def _hora(v):
    """time/datetime/'9:05'/'09:05:00' -> dt.time, o None."""
    if isinstance(v, dt.datetime):
        return v.time()
    if isinstance(v, dt.time):
        return v
    if isinstance(v, str):
        v = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff\xa0]", "", v)                  # marcas invisibles de dirección que Excel/Teams a veces pegan («\u202a14:30\u202c»)
        m = re.match(r"^\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*$", v)
        if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
            return dt.time(int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
    return None


def _fecha(v):
    """datetime/date/'2026-11-19'/'19/11/2026' -> dt.date, o None."""
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, str):
        for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
            try:
                return dt.datetime.strptime(v.strip(), f).date()
            except ValueError:
                pass
    return None


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def lee_origen(path, cierres=None, recepciones=None):
    """Filas del layout anterior como dicts, con valores ya calculados (data_only)."""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb[HOJA]
    head = [c.value for c in ws[1]]
    ix = {h: i for i, h in enumerate(head) if h}
    if "Fecha inicio" in ix:
        raise SystemExit("La hoja ya tiene el layout nuevo; no hay nada que convertir.")
    filas, avisos, sin_hora_cierre = [], [], []
    for n, r in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if all(c in (None, "") for c in r):
            continue
        g = lambda h: r[ix[h]] if h in ix and ix[h] < len(r) else None
        fr, hr = _fecha(g("Fecha de Recepción")), _hora(g("Hora de Recepción"))
        fc, hc = _fecha(g("Fecha de Cierre")), _hora(g("Hora de Cierre"))
        if recepciones and n in recepciones:                          # corrección pedida con --recepcion FILA=AAAA-MM-DD
            avisos.append(f"fila {n}: Fecha de Recepción «{g('Fecha de Recepción')}» corregida a {recepciones[n].isoformat()}")
            fr = recepciones[n]
        if cierres and n in cierres:                                  # corrección pedida con --cierre FILA=AAAA-MM-DD (fila del Excel de origen)
            avisos.append(f"fila {n}: Fecha de Cierre «{g('Fecha de Cierre')}» corregida a {cierres[n].isoformat()}")
            fc = cierres[n]
        for nombre, crudo, f in (("Fecha de Recepción", g("Fecha de Recepción"), fr), ("Fecha de Cierre", g("Fecha de Cierre"), fc)):
            if crudo not in (None, "") and f is None:
                avisos.append(f"fila {n}: «{nombre}» trae «{crudo}», no es una fecha; queda vacía")
        if fr and fc and fc.year > fr.year + 1:
            avisos.append(f"fila {n}: Fecha de Cierre {fc.isoformat()} parece un error de captura (recepción {fr.isoformat()}); se respetó tal cual")
        inicio = dt.datetime.combine(fr, hr or dt.time(0, 0)) if fr else None
        fin = dt.datetime.combine(fc, hc or dt.time(0, 0)) if fc else None
        if fc and not hc:
            sin_hora_cierre.append(n)
        fl = _fecha(g("Fecha de Llegada del Ticket"))
        hl = _hora(g("Hora de Llegada del Ticket"))
        asign = dt.datetime.combine(fl, dt.time(0, 0)) if fl else (dt.datetime.combine(fr, dt.time(0, 0)) if fr else None)
        notas = [str(g("Notas")).strip()] if g("Notas") not in (None, "") else []
        if g("ID de Ticket") not in (None, ""):
            notas.append(f"ID de Ticket anterior: {g('ID de Ticket')}")
        if fl and hl:
            notas.append(f"Llegada anterior: {fl.isoformat()} {hl.strftime('%H:%M')}")
        folio = g("Folio de Ticket (Conekta)")
        filas.append({
            "est": g("Estatus del Ticket") or None, "id": int(folio) if isinstance(folio, (int, float)) else (folio or None), "asig": asign,
            "ag": g("Nombre del Agente"), "ini": inicio, "pc": None, "fin": fin, "tip": g("Subcategoría de Cierre"),
            "tipo": g("Tipo de Agente (auto)") or "", "cat": g("Categoría (auto)") or "", "sla": g("SLA Esperado (auto)"), "notas": " · ".join(notas) or None})
    if sin_hora_cierre:
        avisos.append(f"{len(sin_hora_cierre)} ticket(s) traen fecha de cierre sin hora (p. ej. fila {sin_hora_cierre[0]}); su Fecha Fin queda a las 00:00")
    return filas, avisos


def _c_txt(ref, s, v):
    return f'<c r="{ref}" s="{s}" t="inlineStr"><is><t xml:space="preserve">{escape(str(v))}</t></is></c>'


def _c_num(ref, s, v):
    return f'<c r="{ref}" s="{s}"><v>{v!r}</v></c>' if isinstance(v, float) else f'<c r="{ref}" s="{s}"><v>{v}</v></c>'


def _c_form(ref, s, formula, cache):
    f = escape(formula)
    if cache is None or cache == "":
        return f'<c r="{ref}" s="{s}" t="str"><f>{f}</f><v></v></c>'
    if isinstance(cache, str):
        return f'<c r="{ref}" s="{s}" t="str"><f>{f}</f><v>{escape(cache)}</v></c>'
    return f'<c r="{ref}" s="{s}"><f>{f}</f><v>{cache!r}</v></c>'


def arma_sheetdata(filas):
    out = ['<sheetData>']
    out.append('<row r="1" ht="33.75" customHeight="1">' + "".join(_c_txt(f"{_col(i)}1", NUEVOS['head'], h) for i, h in enumerate(HEAD)) + "</row>")
    for n, f in enumerate(filas, start=2):
        c = []
        if f["est"] is not None:
            c.append(_c_txt(f"A{n}", NUEVOS['txt'], f["est"]))
        if f["id"] is not None:
            c.append(_c_num(f"B{n}", NUEVOS["id"], f["id"]) if isinstance(f["id"], (int, float)) else _c_txt(f"B{n}", NUEVOS['txt'], f["id"]))
        if f["asig"]:
            c.append(_c_num(f"C{n}", NUEVOS['fecha'], float(int(to_excel(f["asig"])))))
        if f["ag"]:
            c.append(_c_txt(f"D{n}", NUEVOS['txt'], f["ag"]))
        for k, col in (("ini", "E"), ("pc", "F"), ("fin", "G")):
            if f[k]:
                c.append(_c_num(f"{col}{n}", NUEVOS["dt"], round(to_excel(f[k]), 10)))
        ini, pc, fin = f["ini"], f["pc"], f["fin"]
        hora_a = round(to_excel(ini) % 1, 10) if ini else ""
        fcie = float(int(to_excel(fin))) if fin else ""
        hora_c = round(to_excel(fin) % 1, 10) if fin else ""
        seg = round((pc - ini).total_seconds()) if ini and pc else ""
        mins = round((fin - pc).total_seconds() / 60) if pc and fin else ""
        c.append(_c_form(f"H{n}", NUEVOS["auto_hora"], f'IF(E{n}="","",MOD(E{n},1))', hora_a))
        c.append(_c_form(f"I{n}", NUEVOS["auto_fecha"], f'IF(G{n}="","",INT(G{n}))', fcie))
        c.append(_c_form(f"J{n}", NUEVOS["auto_hora"], f'IF(G{n}="","",MOD(G{n},1))', hora_c))
        if f["tip"] is not None:
            c.append(_c_txt(f"K{n}", NUEVOS['txt'], f["tip"]))
        c.append(_c_form(f"L{n}", NUEVOS["auto_num"], f'IF(OR(E{n}="",F{n}=""),"",ROUND((F{n}-E{n})*86400,0))', seg))
        c.append(_c_form(f"M{n}", NUEVOS["auto_num"], f'IF(OR(F{n}="",G{n}=""),"",ROUND((G{n}-F{n})*1440,0))', mins))
        c.append(_c_form(f"N{n}", NUEVOS['auto'], f'IFERROR(VLOOKUP(D{n},Agentes!$B:$C,2,0),"")', f["tipo"]))
        c.append(_c_form(f"O{n}", NUEVOS['auto'], f'IFERROR(VLOOKUP(K{n},Hoja1!$A$2:$B$126,2,0),"")', f["cat"]))
        sla = f["sla"]
        c.append(_c_form(f"P{n}", NUEVOS['auto'], f'IFERROR(VLOOKUP(K{n},Hoja1!$A$2:$C$126,3,0),"")', sla if sla is not None else ""))
        if f["notas"]:
            c.append(_c_txt(f"Q{n}", NUEVOS['txt'], f["notas"]))
        out.append(f'<row r="{n}" ht="15" customHeight="1">' + "".join(c) + "</row>")
    out.append("</sheetData>")
    return "".join(out)


def parcha_styles(xml):
    """Agrega el formato de fecha y hora y los estilos de las columnas calculadas."""
    fmt = f'<numFmt numFmtId="{FMT_DT}" formatCode="dd/mm/yyyy\\ hh:mm"/>'
    if "<numFmts" in xml:
        xml = re.sub(r'<numFmts count="(\d+)">', lambda m: f'<numFmts count="{int(m.group(1)) + 1}">', xml, 1)
        xml = xml.replace("</numFmts>", fmt + "</numFmts>", 1)
    else:
        xml = xml.replace("<fonts", f'<numFmts count="1">{fmt}</numFmts><fonts', 1)
    m = re.search(r'<cellXfs count="(\d+)">', xml)
    base = int(m.group(1))
    centrado = '<alignment horizontal="center" vertical="center"/>'
    def xf(fmt, fill):
        return (f'<xf numFmtId="{fmt}" fontId="3" fillId="{fill}" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" '
                f'applyAlignment="1">{centrado}</xf>')
    nuevos = [("dt", xf(FMT_DT, 3)), ("id", xf(1, 3).replace('horizontal="center"', 'horizontal="left"')), ("auto_hora", xf(20, 5)), ("auto_fecha", xf(14, 5)), ("auto_num", xf(1, 5))]
    for i, (k, _) in enumerate(nuevos):
        NUEVOS[k] = base + i
    for k, i in ESTILOS_LIBRO.items():
        NUEVOS[k] = i if i < base else 0
    xml = xml.replace(m.group(0), f'<cellXfs count="{base + len(nuevos)}">', 1)
    xml = xml.replace("</cellXfs>", "".join(x for _, x in nuevos) + "</cellXfs>", 1)
    return xml


def convierte(entrada, salida, cierres=None, recepciones=None):
    filas, avisos = lee_origen(entrada, cierres, recepciones)
    zin = zipfile.ZipFile(entrada)
    wbxml = zin.read("xl/workbook.xml").decode("utf8")
    rels = zin.read("xl/_rels/workbook.xml.rels").decode("utf8")
    rid = re.search(r'<sheet [^>]*name="%s"[^>]*r:id="(rId\d+)"' % re.escape(HOJA), wbxml).group(1)
    destino = re.search(r'<Relationship Id="%s"[^>]*Target="([^"]+)"' % rid, rels) or re.search(r'Target="([^"]+)"[^>]*Id="%s"' % rid, rels)
    hoja_path = "xl/" + destino.group(1).lstrip("/").replace("xl/", "")
    hoja_rels = hoja_path.replace("worksheets/", "worksheets/_rels/") + ".rels"
    sheet = zin.read(hoja_path).decode("utf8")
    styles = parcha_styles(zin.read("xl/styles.xml").decode("utf8"))

    ultima = len(filas) + 1
    sheet = re.sub(r"<dimension ref=\"[^\"]*\"/>", f'<dimension ref="A1:Q{ultima}"/>', sheet, 1)
    sheet = re.sub(r"<sheetViews>.*?</sheetViews>", '<sheetViews><sheetView tabSelected="1" zoomScale="115" zoomScaleNormal="115" workbookViewId="0">'
                   '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/><selection pane="bottomLeft" activeCell="A2" sqref="A2"/></sheetView></sheetViews>', sheet, 1, flags=re.S)
    anchos = [11, 11, 14, 32, 17, 17, 17, 12, 12, 11, 48, 14, 14, 16, 22, 16, 50]
    cols = "<cols>" + "".join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(anchos, 1)) + "</cols>"
    sheet = re.sub(r"<cols>.*?</cols>", cols, sheet, 1, flags=re.S)
    sheet = re.sub(r"<sheetData>.*</sheetData>", lambda _: arma_sheetdata(filas), sheet, 1, flags=re.S)
    sheet = re.sub(r"<dataValidations.*?</dataValidations>", '<dataValidations count="1"><dataValidation type="list" allowBlank="1" sqref="A2:A20000">'
                   '<formula1>"Resuelto,En Espera,Escalado"</formula1></dataValidation></dataValidations>', sheet, 1, flags=re.S)
    sheet = sheet.replace('<legacyDrawing r:id="rId2"/>', "")                                   # los comentarios de las columnas viejas ya no aplican

    hr = zin.read(hoja_rels).decode("utf8") if hoja_rels in zin.namelist() else ""
    quitar = []
    for rel in re.findall(r"<Relationship [^>]*/>", hr):
        if "/comments" in rel or "/vmlDrawing" in rel:
            hr = hr.replace(rel, "")
            quitar.append(re.search(r'Target="\.\./([^"]+)"', rel).group(1))
    quitar = ["xl/" + q for q in quitar]
    wbxml = re.sub(r"(<definedName name=\"_xlnm\._FilterDatabase\" localSheetId=\"\d+\" hidden=\"1\">'%s'!)\$A\$1:\$\w+\$\d+" % re.escape(HOJA), r"\1$A$1:$Q$%d" % ultima, wbxml)
    wbxml = re.sub(r"<calcPr([^>]*)/>", lambda m: "<calcPr" + re.sub(r'\s*fullCalcOnLoad="\d"', "", m.group(1)) + ' fullCalcOnLoad="1"/>', wbxml, 1)
    rels = re.sub(r'<Relationship [^>]*calcChain[^>]*/>', "", rels)
    ct = zin.read("[Content_Types].xml").decode("utf8")
    ct = re.sub(r'<Override PartName="/xl/calcChain.xml"[^>]*/>', "", ct)
    for q in quitar:
        ct = re.sub(r'<Override PartName="/%s"[^>]*/>' % re.escape(q), "", ct)

    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as zout:
        for it in zin.infolist():
            n = it.filename
            if n == "xl/calcChain.xml" or n in quitar:
                continue
            data = zin.read(n)
            if n == hoja_path:
                data = sheet.encode("utf8")
            elif n == hoja_rels:
                data = hr.encode("utf8")
            elif n == "xl/styles.xml":
                data = styles.encode("utf8")
            elif n == "xl/workbook.xml":
                data = wbxml.encode("utf8")
            elif n == "xl/_rels/workbook.xml.rels":
                data = rels.encode("utf8")
            elif n == "[Content_Types].xml":
                data = ct.encode("utf8")
            zout.writestr(it, data)
    return len(filas), avisos


if __name__ == "__main__":
    args = sys.argv[1:]
    cierres, recepciones = {}, {}
    for opcion, destino in (("--cierre", cierres), ("--recepcion", recepciones)):
        while opcion in args:
            i = args.index(opcion)
            fila, _, f = args[i + 1].partition("=")
            destino[int(fila)] = dt.date.fromisoformat(f)
            del args[i:i + 2]
    if len(args) != 2:
        raise SystemExit(__doc__)
    n, av = convierte(args[0], args[1], cierres, recepciones)
    print(f"Convertidos {n} tickets a {args[1]}")
    for a in av[:60]:
        print("AVISO:", a)
    if len(av) > 60:
        print(f"... y {len(av) - 60} avisos más")
