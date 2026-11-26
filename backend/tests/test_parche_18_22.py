"""Parche 18.22: un día en el que solo se cierran tickets también cuenta como día con datos (mueve «Actualizado al» y baja los Pendientes)."""
import datetime as dt
import json

import openpyxl

from app.bitacora import recalculo
from app.data import pipeline as P
from tests.test_bitacora import JEREMY, _libro, amb, cliente, periodo  # noqa: F401

D, T = dt.datetime, dt.time


def _construir(tmp_path, extra):
    ruta = tmp_path / "b.xlsx"
    _libro(ruta)
    wb = openpyxl.load_workbook(ruta)
    extra(wb)
    wb.save(ruta)
    salida = tmp_path / "p.json"
    P.build_period_data(str(ruta), out_path=str(salida))
    return json.load(open(salida, encoding="utf-8"))["periods"]["2026-10"]


def _cerrar_500002(wb, dia=6):
    for fila in wb["Tickets Diarios"].iter_rows(min_row=2):
        if fila[5].value == 500002:
            fila[11].value, fila[12].value, fila[13].value = "Resuelto", D(2026, 10, dia), T(10, 0)


def test_sin_cierres_nuevos_el_corte_es_el_ultimo_dia_con_ticket_o_kpi(tmp_path):
    p = _construir(tmp_path, lambda wb: None)
    assert p["corte"] == "2026-10-05" and p["pendientes"]["total"] == 1


def test_un_dia_solo_de_cierres_mueve_el_corte_y_baja_los_pendientes(tmp_path):
    p = _construir(tmp_path, _cerrar_500002)
    assert p["corte"] == "2026-10-06"
    assert p["pendientes"]["total"] == 0


def test_con_kpi_ese_mismo_dia_sale_igual(tmp_path):
    def f(wb):
        _cerrar_500002(wb)
        wb["KPIs Diarios"].append([D(2026, 10, 6), "Jose Alberto Flores Dueñas", "Experts/SMB", 98, 99, 40, 20, None])
    p = _construir(tmp_path, f)
    assert p["corte"] == "2026-10-06" and p["pendientes"]["total"] == 0


def test_un_cierre_con_fecha_futura_no_mueve_el_corte(tmp_path):
    manana = dt.date.today() + dt.timedelta(days=30)

    def f(wb):
        for fila in wb["Tickets Diarios"].iter_rows(min_row=2):
            if fila[5].value == 500002:
                fila[11].value, fila[12].value = "Resuelto", D(manana.year, manana.month, manana.day)
    p = _construir(tmp_path, f)
    assert p["corte"] == "2026-10-05"


def test_una_celda_de_cierre_con_texto_no_rompe_el_calculo(tmp_path):
    def f(wb):
        for fila in wb["Tickets Diarios"].iter_rows(min_row=2):
            if fila[5].value == 500002:
                fila[12].value = "pendiente de capturar"
    p = _construir(tmp_path, f)
    assert p["corte"] == "2026-10-05"


def test_cerrar_un_ticket_desde_el_dash_mueve_el_corte(amb):
    """Carga desde el dash que solo cierra un folio: «Actualizado al» pasa al día del cierre y el pendiente baja."""
    c = cliente("Dirección", JEREMY)
    assert periodo(amb, "2026-10")["corte"] == "2026-10-05"
    fila = {"flle": "2026-10-05", "hlle": "08:00", "fecha": "2026-10-05", "hora": "08:20", "folio": "500002", "emp": "89127",
            "sub": "Panel - Agregar Usuario", "est": "Resuelto", "fcie": "2026-10-06", "hcie": "10:00"}
    r = c.post("/api/bitacora/cargas/confirmar", json={"modulo": "tickets", "filas": [fila], "dup": "omitir"})
    assert r.status_code == 200, r.text
    recalculo.recalcular()
    p = periodo(amb, "2026-10")
    assert p["corte"] == "2026-10-06" and p["pendientes"]["total"] == 0


def test_una_fecha_escrita_como_texto_se_entiende(tmp_path):
    def f(wb):
        for fila in wb["Tickets Diarios"].iter_rows(min_row=2):
            if fila[5].value == 500002:
                fila[11].value, fila[12].value, fila[13].value = "Resuelto", "06/10/2026", T(10, 0)
    p = _construir(tmp_path, f)
    assert p["corte"] == "2026-10-06" and p["pendientes"]["total"] == 0


def test_una_celda_de_cierre_ilegible_deja_el_ticket_con_su_estatus(tmp_path):
    def f(wb):
        for fila in wb["Tickets Diarios"].iter_rows(min_row=2):
            if fila[5].value == 500002:
                fila[11].value, fila[12].value = "Resuelto", "pendiente de capturar"
    p = _construir(tmp_path, f)
    assert p["corte"] == "2026-10-05" and p["pendientes"]["total"] == 0        # Resuelto sin fecha: no cuenta como pendiente
