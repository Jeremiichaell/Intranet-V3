"""Descarga en Excel de los tickets pendientes (24-oct-2026, idea de Jeremy).

Quien consulta la pestaña Pendientes (Supervisor o Dirección) puede bajar, sin entrar a SharePoint, el detalle de los tickets
pendientes de la bitácora al corte que está viendo. Se arma en el servidor con la copia más reciente de la bitácora que deja el
proceso de actualización (cada hora): el navegador nunca recibe la lista de folios, solo el archivo cuando se pide.

Mismas reglas que el cuadro de Pendientes (ver build_seguimiento_pendientes): pendiente = En Espera o Escalado (o sin estatus y sin
cierre) al corte; antigüedad en días hábiles; fuera de SLA = en gestión del equipo (sin escalar) y con más de 72 horas hábiles.
"""
import io
import os
from datetime import date, datetime

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.data import pipeline as P
from app.xlsx_seguro import proteger_libro

SHEET_TICKETS = "Pendientes"
EXTRA_COLS = ["Antigüedad (días hábiles)", "SLA (días hábiles)", "Fuera de SLA"]
NOTAS = "Notas"          # comentarios del equipo de calidad / supervisión sobre cada ticket; va siempre al final del archivo


def limpiar_nota(v):
    """Presentación mínima de una nota capturada a mano: sin espacios de más, primera letra en mayúscula y punto final.
    No corrige ortografía ni cambia el contenido (eso se hace al capturar la nota en la bitácora)."""
    if v is None:
        return None
    t = " ".join(str(v).split())
    if not t:
        return None
    for i, ch in enumerate(t):
        if ch.isalpha():
            t = t[:i] + ch.upper() + t[i + 1:]
            break
    if t[-1] not in '.!?…)"':
        t += "."
    return t


def bitacora_copy_path() -> str:
    """Dónde deja el proceso de actualización la copia de la bitácora (junto a period_data.json, salvo que se configure otra ruta)."""
    from app.routers.dashboard import PERIOD_DATA_PATH
    return os.environ.get("BITACORA_COPY_PATH") or os.path.join(os.path.dirname(PERIOD_DATA_PATH), "bitacora_actual.xlsx")


def hojas_efectivas(ruta: str, con_kpi: bool = True):
    """(tickets, kpis) tal como los ve el dashboard: la copia de la bitácora más lo cargado desde el dashboard (parche 18.19: si la fuente es la base,
    las hojas de operación salen de la base). Cada uno es (headers, idx, rows)."""
    wb = openpyxl.load_workbook(ruta, data_only=True)
    cap = None
    try:
        from app.bitacora import db as _bdb, overlay as _ov, fuente as _fu
        if _bdb.activo():
            cap = _ov.capa()
            if _fu.es_base():
                _fu.a_base(wb, cap)
    except Exception:
        import logging
        logging.getLogger("pendientes").exception("No se pudo leer la base; se usa la copia de la bitácora tal cual")
        wb = openpyxl.load_workbook(ruta, data_only=True)
        cap = None
    tk = P.load_sheet(wb, "Tickets Diarios")
    kpi = P.load_sheet(wb, "KPIs Diarios") if (con_kpi or cap is not None) and "KPIs Diarios" in wb.sheetnames else ([], {}, [])
    if cap is not None:
        tc = P.load_sheet(wb, "Calidad Interna - Tech Champs")
        ex = P.load_sheet(wb, "Calidad Interna - Experts")
        agentes_cat, _t = _ov.catalogos(wb)
        altas = sorted(cap.get("altas", {}).values(), key=lambda a: (a["ing"], a["emp"]))
        agentes_cat = _ov.agentes_con_altas(agentes_cat, altas)
        _ov.fusionar(cap, agentes_cat, kpi, tk, tc, ex)
    return tk, kpi


def tickets_efectivos(ruta: str, con_marcas: bool = True):
    """Hoja 'Tickets Diarios' tal como la ve el dashboard. Con con_marcas (por omisión) también lo que los agentes marcaron en «Mis pendientes»
    (parche 19.2.0): un pendiente que el agente cerró cuenta como resuelto aunque la bitácora todavía lo tenga abierto. Devuelve (headers, idx, rows)."""
    tk, _kpi = hojas_efectivas(ruta, con_kpi=False)
    if con_marcas:
        try:
            from app.auxiliares import pendientes as _pa
            _pa.aplicar(tk[1], tk[2])
        except Exception:
            import logging
            logging.getLogger("pendientes").exception("No se pudieron aplicar las marcas de los agentes; se muestra la bitácora tal cual")
    return tk


def pendientes_detalle(wb, corte: date, tk=None, asig=None, actual=False) -> dict:
    """Tickets pendientes al 'corte' con todas las columnas de la bitácora más antigüedad, SLA y fuera de SLA.
    actual=True: solo lo que sigue abierto hoy (meses ya cerrados). asig='todos' o 'AAAA-MM': además se filtra por el mes de asignación (2-dic-2026)."""
    headers, idx, rows = tk if tk is not None else P.load_sheet(wb, "Tickets Diarios")
    cols = [h for h in headers if h and h != NOTAS]
    keep = [(h, idx[h]) for h in cols]
    filas = []
    for r in rows:
        fr = r[idx["Fecha de Recepción"]]
        if fr is None or P.d(fr) > corte or not P.es_abierto_al_corte(r, idx, corte, actual):
            continue
        if asig and asig != "todos":
            va = (r[idx["Fecha de Llegada del Ticket"]] if "Fecha de Llegada del Ticket" in idx else None) or fr
            if P.d(va).strftime("%Y-%m") != asig:
                continue
        st = r[idx["Estatus del Ticket"]]
        dias = P.dias_habiles(P.d(fr), corte)
        sla = P._sla_dias(r[idx["SLA Esperado (auto)"]])
        fuera = bool(sla is not None and dias > sla and st != "Escalado")
        valores = [r[i] for _, i in keep]
        if "Estatus del Ticket" in cols and not st:
            valores[cols.index("Estatus del Ticket")] = "Sin estatus"
        nota = limpiar_nota(r[idx[NOTAS]]) if NOTAS in idx else None
        filas.append((r[idx["Nombre del Agente"]] or "(sin agente)", dias, valores + [dias, sla, "Sí" if fuera else "No", nota]))
    filas.sort(key=lambda t: (-t[1], str(t[0])))                       # más antiguos primero
    todas = cols + EXTRA_COLS + [NOTAS]
    # Se omiten las columnas de la bitácora que vienen vacías en todos los pendientes (p. ej. ID de Ticket o la fecha de cierre).
    # Notas nunca se omite: aunque todavía no haya comentarios, es donde se espera verlos.
    vacias = {i for i, h in enumerate(cols) if all(f[2][i] in (None, "") for f in filas)} if filas else set()
    ok = [i for i in range(len(todas)) if i not in vacias]
    return {"corte": corte, "columnas": [todas[i] for i in ok], "filas": [[f[2][i] for i in ok] for f in filas],
            "agentes": [f[0] for f in filas]}


def ultimo_dia_con_datos(wb, tk=None) -> date:
    _, idx, rows = tk if tk is not None else P.load_sheet(wb, "Tickets Diarios")
    fechas = [P.d(r[idx["Fecha de Recepción"]]) for r in rows if r[idx["Fecha de Recepción"]] is not None]
    return max(fechas)


def construir_xlsx(detalle: dict, generado: datetime) -> bytes:
    cols, filas = detalle["columnas"], detalle["filas"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = SHEET_TICKETS
    ws.append(cols)
    cab = PatternFill("solid", fgColor="F3E3DC")
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = cab
        c.alignment = Alignment(vertical="center", wrap_text=True)
    k_fuera = cols.index("Fuera de SLA")
    k_nota = cols.index(NOTAS)
    for f in filas:
        ws.append([_celda(v) for v in f])
    for row in ws.iter_rows(min_row=2):
        for c in row:
            if isinstance(c.value, datetime):
                c.number_format = "dd/mm/yyyy"
            elif hasattr(c.value, "hour") and not isinstance(c.value, datetime):
                c.number_format = "hh:mm"
        if row[k_fuera].value == "Sí":
            row[k_fuera].font = Font(bold=True, color="C0392B")
        row[k_nota].alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for i, h in enumerate(cols, start=1):
        largo = max([len(str(h))] + [len(str(f[i - 1])) for f in filas[:200] if f[i - 1] is not None])
        ws.column_dimensions[get_column_letter(i)].width = 70 if i - 1 == k_nota else min(max(11, largo + 2), 60)

    rs = wb.create_sheet("Resumen")
    total = len(filas)
    esc = sum(1 for f in filas if f[cols.index("Estatus del Ticket")] == "Escalado")
    fuera = sum(1 for f in filas if f[k_fuera] == "Sí")
    rs.append(["Tickets pendientes de Conekta"])
    rs["A1"].font = Font(bold=True, size=14)
    rs.append(["Corte", detalle["corte"].strftime("%d/%m/%Y")])
    rs.append(["Generado", generado.strftime("%d/%m/%Y %H:%M") + " (hora de México)"])
    rs.append([])
    rs.append(["Pendientes", total])
    rs.append(["Escalados (ya están en otras áreas)", esc])
    rs.append(["En seguimiento (a cargo del equipo)", total - esc])
    rs.append(["Fuera de SLA", fuera])
    rs.append(["Con nota del equipo", sum(1 for f in filas if f[k_nota])])
    rs.append([])
    rs.append(["Fuera de SLA = tickets en gestión del equipo, sin escalar a otra área, que superaron el SLA de 72 horas hábiles."])
    rs.append(["Antigüedad en días hábiles (lunes a viernes) desde la fecha de recepción hasta el corte."])
    rs.append([])
    rs.append(["Agente", "Pendientes", "Fuera de SLA"])
    for c in rs[14]:
        c.font = Font(bold=True)
        c.fill = cab
    por = {}
    for ag, f in zip(detalle["agentes"], filas):
        a = por.setdefault(ag, [0, 0])
        a[0] += 1
        a[1] += 1 if f[k_fuera] == "Sí" else 0
    for ag, (t, fu) in sorted(por.items(), key=lambda kv: (-kv[1][0], kv[0])):
        rs.append([ag, t, fu])
    rs.column_dimensions["A"].width = 44
    rs.column_dimensions["B"].width = 14
    rs.column_dimensions["C"].width = 14
    proteger_libro(wb)  # notas y nombres que empiezan con = + - @ quedan como texto, nunca como fórmula
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _celda(v):
    return v
