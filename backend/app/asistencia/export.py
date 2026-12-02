"""
Descarga del histórico de asistencia (Excel) de un periodo que elige quien descarga.

Las filas las arma el navegador con lo mismo que ya se ve en pantalla (asistencia A/R/F calculada con las checadas, incidencias del supervisor y
guardias), así el archivo y el dashboard nunca discrepan; el servidor solo valida, resume y le da formato. Hoja «Resumen» (por agente: A, R, F, FJ, FI,
D, V, INCG, G, GP, horas en sitio y extra) y hoja «Detalle» (un renglón por agente y día, con entrada, salida, incidencia de RH y motivo).
*** Contiene datos de personal: solo Supervisor y Dirección. ***
"""
from __future__ import annotations

import io
import datetime as dt
from typing import Any, Dict, List

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.xlsx_seguro import proteger_libro

CODIGOS = ["A", "R", "FJ", "FI", "D", "V", "VU", "INCG", "BAJA", "G", "GP"]       # la F ya no existe (31-oct-2026): toda falta es FI
NOMBRES = {"A": "Asistencia", "R": "Retardo", "F": "Falta", "FJ": "Falta justificada", "FI": "Falta injustificada", "D": "Descanso", "V": "Vacaciones", "VU": "Vacación urgente", "RM": "Retardo puesto a mano", "AM": "Asistencia puesta a mano",
           "INCG": "Incapacidad", "BAJA": "Baja del proyecto", "G": "Guardia", "GP": "Guardia presencial", "": "Sin registro"}
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
FUENTES = {"checadas": "Checadas", "supervisor": "Supervisor", "guardia": "Guardia (app)", "calculado": "Calculado", "": ""}
MAX_FILAS = 6000


def _h(m) -> str:
    return "" if m is None else f"{int(m) // 60}:{int(m) % 60:02d}"


def construir_xlsx(filas: List[Dict[str, Any]], desde: str, hasta: str, generado: dt.datetime, quien: str) -> bytes:
    filas = sorted((dict(r, e="FI") if r.get("e") == "F" else r for r in filas), key=lambda r: (r["a"].lower(), r["f"]))      # una F de antes se lee como FI
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Resumen"
    azul = PatternFill("solid", fgColor="F45B2E")
    blanco = Font(bold=True, color="FFFFFF")

    ws["A1"] = "Asistencia: histórico del periodo"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = f"Periodo: {desde} a {hasta}"
    ws["A3"] = f"Generado: {generado.strftime('%d/%m/%Y %H:%M')} (hora de México) · por {quien}"
    ws["A4"] = "A asistencia · R retardo · FJ falta justificada · FI falta injustificada (toda falta lo es mientras el supervisor no la justifique) · D descanso · V vacaciones · INCG incapacidad · G guardia en casa · GP guardia presencial."
    ws["A4"].font = Font(italic=True, color="666666")
    cab = ["Agente"] + [f"{c} · {NOMBRES[c]}" for c in CODIGOS] + ["Faltas injustificadas (FI)", "Horas en sitio", "Horas extra"]
    for i, t in enumerate(cab, 1):
        c = ws.cell(row=6, column=i, value=t)
        c.fill, c.font, c.alignment = azul, blanco, Alignment(wrap_text=True, vertical="center", horizontal="center")
    ws.row_dimensions[6].height = 44
    por: Dict[str, Dict[str, Any]] = {}
    for r in filas:
        d = por.setdefault(r["a"], {"n": {c: 0 for c in CODIGOS}, "sitio": 0, "extra": 0})
        if r.get("e") in d["n"]:
            d["n"][r["e"]] += 1
        d["sitio"] += int(r.get("min") or 0)
        d["extra"] += int(r.get("ex") or 0)
    fila = 7
    tot = {c: 0 for c in CODIGOS}
    tot_s = tot_e = 0
    for nombre in sorted(por, key=str.lower):
        d = por[nombre]
        ws.cell(row=fila, column=1, value=nombre)
        for j, c in enumerate(CODIGOS, 2):
            ws.cell(row=fila, column=j, value=d["n"][c]).alignment = Alignment(horizontal="center")
            tot[c] += d["n"][c]
        k = len(CODIGOS) + 2
        ws.cell(row=fila, column=k, value=d["n"]["FI"]).alignment = Alignment(horizontal="center")
        ws.cell(row=fila, column=k + 1, value=_h(d["sitio"]) if d["sitio"] else "").alignment = Alignment(horizontal="center")
        ws.cell(row=fila, column=k + 2, value=_h(d["extra"]) if d["extra"] else "").alignment = Alignment(horizontal="center")
        tot_s += d["sitio"]
        tot_e += d["extra"]
        fila += 1
    ws.cell(row=fila, column=1, value="Total").font = Font(bold=True)
    for j, c in enumerate(CODIGOS, 2):
        x = ws.cell(row=fila, column=j, value=tot[c])
        x.font, x.alignment = Font(bold=True), Alignment(horizontal="center")
    k = len(CODIGOS) + 2
    for col, v in ((k, tot["FI"]), (k + 1, _h(tot_s) if tot_s else ""), (k + 2, _h(tot_e) if tot_e else "")):
        x = ws.cell(row=fila, column=col, value=v)
        x.font, x.alignment = Font(bold=True), Alignment(horizontal="center")
    ws.column_dimensions["A"].width = 38
    for i in range(2, len(cab) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 14
    ws.freeze_panes = "B7"

    wd = wb.create_sheet("Detalle")
    cab2 = ["Fecha", "Día", "Agente", "Estado", "Código", "Entrada", "Salida", "Horas en sitio", "Horas extra", "Incidencia de RH", "Motivo", "Origen"]
    for i, t in enumerate(cab2, 1):
        c = wd.cell(row=1, column=i, value=t)
        c.fill, c.font, c.alignment = azul, blanco, Alignment(horizontal="center", vertical="center")
    for n, r in enumerate(filas, 2):
        try:
            dia = DIAS[dt.date.fromisoformat(r["f"]).weekday()]
        except ValueError:
            dia = ""
        vals = [r["f"], dia, r["a"], NOMBRES.get(r.get("e") or "", r.get("e") or ""), r.get("e") or "", r.get("ent") or "", r.get("sal") or "",
                _h(r.get("min")) if r.get("min") else "", _h(r.get("ex")) if r.get("ex") else "", r.get("inc") or "", r.get("mot") or "", FUENTES.get(r.get("fu") or "", r.get("fu") or "")]
        for i, v in enumerate(vals, 1):
            wd.cell(row=n, column=i, value=v)
    for i, w in enumerate([12, 12, 38, 20, 8, 9, 9, 13, 11, 26, 40, 16], 1):
        wd.column_dimensions[get_column_letter(i)].width = w
    wd.freeze_panes = "A2"
    wd.auto_filter.ref = f"A1:{get_column_letter(len(cab2))}{max(2, len(filas) + 1)}"

    proteger_libro(wb)  # textos que empiezan con = + - @ quedan como texto, nunca como fórmula
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
