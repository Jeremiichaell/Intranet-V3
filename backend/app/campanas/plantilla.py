"""Plantilla Excel del layout de personal de una campaña (la descarga el asistente de «Nueva campaña» y el botón «Plantilla» del Equipo)."""
from __future__ import annotations

import io
from typing import Any, Dict, List, Optional


def columnas(c: Optional[Dict[str, Any]]) -> List[str]:
    """Encabezados según la campaña: la Posición solo aparece si la campaña definió posiciones (y Posición 2 y 3 si los agentes rotan)."""
    pos = list((c or {}).get("posiciones") or [])
    multi = bool((c or {}).get("multi"))
    cols = ["No. de Empleado", "Apellido Paterno", "Apellido Materno", "Nombre(s)", "Fecha de Ingreso", "Campaña", "Rol"]
    if pos:
        cols += ["Posición (principal)", "Posición 2", "Posición 3"] if multi else ["Posición"]
    return cols + ["Hora de Entrada", "Hora de Salida", "Inicio de Comida", "Fin de Comida", "Correo"]


def ejemplo(c: Optional[Dict[str, Any]]) -> List[List[str]]:
    nombre = (c or {}).get("nombre") or "Nueva campaña"
    pos = list((c or {}).get("posiciones") or [])
    multi = bool((c or {}).get("multi"))
    p = (pos[0] if pos else "")
    ext = ([p] + (["", ""] if multi else [])) if pos else []
    vacias = (["", ""] if multi else []) if pos else []
    return [["100001", "Pérez", "López", "Ana María", "2026-01-12", nombre, "Supervisor"] + ([""] + vacias if pos else []) + ["09:00", "18:00", "", "", "ana.perez@ejemplo.com"],
            ["100002", "García", "Ruiz", "Luis", "2026-01-12", nombre, "Team Leader"] + ([""] + vacias if pos else []) + ["09:00", "18:00", "", "", "luis.garcia@ejemplo.com"],
            ["100003", "Soto", "", "María Fernanda", "2026-02-02", nombre, "Agente"] + ext + ["09:00", "18:00", "14:00", "15:00", ""]]


# Se conservan estos nombres para que las pruebas y el lector sepan cuáles son las filas de ejemplo de la plantilla básica (sin campaña)
ENCABEZADOS = columnas(None)
EJEMPLO = ejemplo(None)


def instrucciones(c: Optional[Dict[str, Any]]) -> List[str]:
    pos = list((c or {}).get("posiciones") or [])
    t = [
        "Layout de personal de una campaña",
        "",
        "Una fila por persona. Las filas de ejemplo (100001 a 100003) se borran antes de cargar.",
        "No. de Empleado: de 3 a 12 dígitos y único en todo el dashboard (es el mismo número del checador). Un Team Leader o Supervisor puede estar en otra campaña con el mismo número.",
        "Apellido Paterno y Nombre(s) son obligatorios; el Apellido Materno es opcional. Solo letras.",
        "Fecha de Ingreso: AAAA-MM-DD o DD/MM/AAAA (si falta se toma el inicio de operación de la campaña).",
        "Campaña: ya viene llena; no la cambies.",
        "Rol: Agente, Team Leader o Supervisor. Define los permisos: solo los Agentes marcan en Auxiliares; Team Leader y Supervisor ven y modifican lo mismo en su campaña.",
    ]
    if pos:
        t.append("Posición (solo Agentes): " + ", ".join(pos) + ". " + ("Un agente puede rotar: la primera es la principal y puede llenar Posición 2 y 3." if (c or {}).get("multi") else "Cada agente tiene una sola."))
    else:
        t.append("Esta campaña no tiene posiciones: todos los agentes hacen lo mismo y el layout no pide Posición. Si más adelante hay áreas distintas, se agregan en la campaña.")
    t += [
        "Hora de Entrada y Hora de Salida: HH:MM en 24 horas (por ejemplo 09:00). Obligatorias para todos (agentes, Team Leader y Supervisor). Las columnas de hora ya vienen como texto y avisan si algo no es HH:MM.",
        "Inicio y Fin de Comida: solo agentes y opcionales, pero van los dos o ninguno. La comida debe caer dentro del turno. Los líderes no marcan comida.",
        "Correo: obligatorio para Team Leader y Supervisor (con él entran al dash). No se usa para los agentes.",
        "Debe haber al menos un Agente o un Supervisor: un Team Leader solo no basta.",
        "RH debe dar de alta el mismo No. de Empleado en el checador biométrico para que su checada llegue al dashboard.",
    ]
    return t


def generar(c: Optional[Dict[str, Any]] = None) -> bytes:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    cols = columnas(c)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Personal"
    ws.append(cols)
    for f in ejemplo(c):
        ws.append(f)
    for cell in ws[1]:
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="2F5597")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    for i in range(1, len(cols) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 20 if cols[i - 1] in ("Correo", "Campaña", "Nombre(s)") else 16
    ws.column_dimensions[get_column_letter(cols.index("Correo") + 1)].width = 30
    ws.row_dimensions[1].height = 32
    ws.freeze_panes = "A2"
    texto = [i + 1 for i, h in enumerate(cols) if h in ("No. de Empleado", "Fecha de Ingreso", "Hora de Entrada", "Hora de Salida", "Inicio de Comida", "Fin de Comida")]
    for fila in range(2, 502):                                   # capturas como texto para que Excel no cambie «09:00» ni los números de empleado
        for col in texto:
            ws.cell(row=fila, column=col).number_format = "@"
            ws.cell(row=fila, column=col).fill = PatternFill("solid", fgColor="FFF2CC")
    for h in ("Hora de Entrada", "Hora de Salida", "Inicio de Comida", "Fin de Comida"):      # solo HH:MM; si alguien teclea otra cosa, Excel avisa
        L = get_column_letter(cols.index(h) + 1)
        dvh = DataValidation(type="custom", formula1=f'OR({L}2="",AND(LEN({L}2)=5,MID({L}2,3,1)=":",ISNUMBER(--LEFT({L}2,2)),ISNUMBER(--RIGHT({L}2,2))))',
                             allow_blank=True, showErrorMessage=True, errorTitle="Hora", error="Escribe la hora como HH:MM en 24 horas, por ejemplo 09:00 o 14:30.",
                             showInputMessage=True, promptTitle="Hora", prompt="HH:MM en 24 horas. Ejemplo: 09:00")
        ws.add_data_validation(dvh)
        dvh.add(f"{L}2:{L}501")
    dv = DataValidation(type="list", formula1='"Agente,Team Leader,Supervisor"', allow_blank=True, showErrorMessage=True, errorTitle="Rol", error="Usa Agente, Team Leader o Supervisor.")
    ws.add_data_validation(dv)
    rl = get_column_letter(cols.index("Rol") + 1)
    dv.add(f"{rl}2:{rl}501")
    pos = list((c or {}).get("posiciones") or [])
    if pos:
        lista = ",".join(pos)
        if len(lista) < 250:
            dvp = DataValidation(type="list", formula1=f'"{lista}"', allow_blank=True, showErrorMessage=True, errorTitle="Posición", error="Usa una de las posiciones de la campaña.")
            ws.add_data_validation(dvp)
            for i, h in enumerate(cols):
                if h.startswith("Posición"):
                    L = get_column_letter(i + 1)
                    dvp.add(f"{L}2:{L}501")
    ins = wb.create_sheet("Instrucciones")
    for t in instrucciones(c):
        ins.append([t])
    ins["A1"].font = Font(bold=True, size=13)
    ins.column_dimensions["A"].width = 140
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
