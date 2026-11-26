"""Descarga en Excel de los tickets pendientes (24-oct-2026)."""
import io
import os
from datetime import date, time

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.data import pipeline as P
from app.main import app
from app.routers import dashboard as dash
from tests.test_asistencia import session_cookie
from tests.test_seguimiento import COLS, IDX, row

CORTE = date(2026, 10, 21)  # miércoles
FILAS = [
    row(date(2026, 10, 1), 1, agente="Ana", st="En Espera", sub="Tema A", sla="72 hrs hábiles"),    # 14 días hábiles: fuera de SLA
    row(date(2026, 10, 20), 2, agente="Ana", st="En Espera", sub="Tema B", sla="72 hrs hábiles"),   # reciente: dentro
    row(date(2026, 10, 1), 3, agente="Luis", st="Escalado", sub="Tema C", sla="72 hrs hábiles"),     # escalado: nunca fuera de SLA
    row(date(2026, 10, 2), 4, agente="Luis", st="Resuelto", cierre=date(2026, 10, 3)),              # cerrado: no sale
    row(date(2026, 10, 22), 5, agente="Luis", st="En Espera"),                                      # después del corte: no sale
]


@pytest.fixture()
def copia(tmp_path, monkeypatch):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Tickets Diarios"
    ws.append(COLS)
    for f in FILAS:
        ws.append(f)
    ruta = tmp_path / "bitacora_actual.xlsx"
    wb.save(ruta)
    monkeypatch.setenv("BITACORA_COPY_PATH", str(ruta))
    monkeypatch.setattr(dash, "PERIOD_DATA_PATH", str(tmp_path / "period_data.json"))
    return ruta


def cliente(perfil="Supervisor"):
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie(perfil=perfil))
    return c


def leer(resp):
    return openpyxl.load_workbook(io.BytesIO(resp.content))


def test_baja_los_pendientes_con_las_mismas_reglas_del_cuadro(copia):
    for perfil in ("Supervisor", "Dirección"):
        r = cliente(perfil).get("/api/pendientes/conekta/export?corte=2026-10-21")
        assert r.status_code == 200 and "Pendientes_Conekta_2026-10-21.xlsx" in r.headers["content-disposition"]
        ws = leer(r)["Pendientes"]
        cab = [c.value for c in ws[1]]
        folios = [ws.cell(i, cab.index("Folio de Ticket (Conekta)") + 1).value for i in range(2, ws.max_row + 1)]
        assert folios == [1, 3, 2]                                          # más antiguos primero; sin el cerrado ni el posterior al corte
        fuera = {ws.cell(i, cab.index("Folio de Ticket (Conekta)") + 1).value: ws.cell(i, cab.index("Fuera de SLA") + 1).value
                 for i in range(2, ws.max_row + 1)}
        assert fuera == {1: "Sí", 3: "No", 2: "No"}


def test_coincide_con_el_cuadro_de_pendientes(copia):
    wb = openpyxl.load_workbook(copia, data_only=True)
    _, idx, rows = P.load_sheet(wb, "Tickets Diarios")
    sg = P.build_seguimiento_pendientes(rows, idx, CORTE)
    d = __import__("app.data.pendientes_export", fromlist=["x"]).pendientes_detalle(wb, CORTE)
    assert len(d["filas"]) == sg["total"] == 3
    k = d["columnas"].index("Fuera de SLA")
    assert sum(1 for f in d["filas"] if f[k] == "Sí") == sg["fuera_sla"] == 1


def test_resumen_y_corte_por_omision(copia):
    wb = leer(cliente().get("/api/pendientes/conekta/export"))               # sin corte: último día con datos (22-oct)
    resumen = {r[0]: r[1] for r in wb["Resumen"].iter_rows(values_only=True) if r and r[0]}
    assert resumen["Pendientes"] == 4 and resumen["Fuera de SLA"] == 1 and resumen["Escalados (ya están en otras áreas)"] == 1


def test_permisos_y_errores(copia, monkeypatch):
    assert TestClient(app, base_url="https://testserver").get("/api/pendientes/conekta/export").status_code == 401
    assert cliente().get("/api/pendientes/getnet/export").status_code == 404
    assert cliente().get("/api/pendientes/conekta/export?corte=no-es-fecha").status_code == 400
    monkeypatch.setenv("BITACORA_COPY_PATH", str(copia) + ".noexiste")
    assert cliente().get("/api/pendientes/conekta/export").status_code == 503


def test_las_notas_van_al_final_y_se_presentan_bien(copia):
    """Las notas que el equipo captura en la columna Notas de la bitácora salen al final del Excel, con mayúscula inicial y punto final."""
    wb = openpyxl.load_workbook(copia)
    ws = wb["Tickets Diarios"]
    col = len(COLS) + 1
    ws.cell(1, col, "Notas")
    ws.cell(2, col, "  reforzar con   el agente el cierre del ticket ")      # folio 1
    ws.cell(4, col, "Ya quedó. ")                                           # folio 3
    wb.save(copia)
    r = cliente().get("/api/pendientes/conekta/export?corte=2026-10-21")
    wbx = leer(r)
    ws = wbx["Pendientes"]
    cab = [c.value for c in ws[1]]
    assert cab[-1] == "Notas" and cab[-2] == "Fuera de SLA"
    notas = [ws.cell(i, len(cab)).value for i in range(2, ws.max_row + 1)]            # orden: folios 1, 3, 2
    assert notas == ["Reforzar con el agente el cierre del ticket.", "Ya quedó.", None]
    resumen = {x[0]: x[1] for x in wbx["Resumen"].iter_rows(values_only=True) if x and x[0]}
    assert resumen["Con nota del equipo"] == 2


def test_la_columna_notas_sale_aunque_nadie_haya_escrito(copia):
    ws = leer(cliente().get("/api/pendientes/conekta/export?corte=2026-10-21"))["Pendientes"]
    assert [c.value for c in ws[1]][-1] == "Notas"


def test_pendientes_no_deja_formulas_activas():
    from app.xlsx_seguro import proteger_libro
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Nota", "Agente"])
    ws.append(['=HYPERLINK("http://x.test","a")', "@alguien"])
    assert proteger_libro(wb) == 2
    assert all(c.data_type == "s" for c in ws[2])
