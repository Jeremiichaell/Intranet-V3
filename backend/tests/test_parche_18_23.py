"""Parche 18.23: una cifra escrita como texto (p. ej. el CSAT «97.0%» del 6-nov) ya no tira el recálculo."""
import datetime as dt
import json

import openpyxl

from app.data import pipeline as P
from tests.test_bitacora import _libro

D = dt.datetime


def _construir(tmp_path, extra):
    ruta = tmp_path / "b.xlsx"
    _libro(ruta)
    wb = openpyxl.load_workbook(ruta)
    extra(wb)
    wb.save(ruta)
    salida = tmp_path / "p.json"
    P.build_period_data(str(ruta), out_path=str(salida))
    return json.load(open(salida, encoding="utf-8"))["periods"]["2026-10"]


def _kpi(wb, dia, nombre, tipo, cal, csat, r1, rf):
    wb["KPIs Diarios"].append([D(2026, 10, dia), nombre, tipo, cal, csat, r1, rf, None])


def test_un_csat_con_signo_de_porcentaje_se_lee_como_numero(tmp_path):
    p0 = _construir(tmp_path, lambda wb: None)
    p = _construir(tmp_path, lambda wb: _kpi(wb, 5, "Jose Alberto Flores Dueñas", "Experts/SMB", 98, "97.0%", 40, 20))
    assert p["kpis"]["csat"]["exp"] is not None
    n0 = p0["kpis"]["csat"]["n_exp"]
    assert p["kpis"]["csat"]["n_exp"] == n0 + 1
    assert 95 < p["kpis"]["csat"]["exp"] < 100                       # 97.0% cuenta como 97, no como 0.97 ni como texto


def test_comas_espacios_y_texto_ilegible(tmp_path):
    def f(wb):
        _kpi(wb, 5, "Jose Alberto Flores Dueñas", "Experts/SMB", " 96,5 % ", "n/a", 40, 20)
    p = _construir(tmp_path, f)
    base = _construir(tmp_path, lambda wb: None)
    assert p["kpis"]["calidad"]["n_exp"] == base["kpis"]["calidad"]["n_exp"] + 1
    assert p["kpis"]["csat"]["n_exp"] == base["kpis"]["csat"]["n_exp"]    # «n/a» se ignora, el resto del renglón cuenta


def test_horas_en_las_columnas_de_tiempo(tmp_path):
    def f(wb):
        _kpi(wb, 5, "Jose Alberto Flores Dueñas", "Experts/SMB", 98, 99, dt.timedelta(minutes=12, seconds=30), dt.timedelta(hours=1, minutes=30))
    p = _construir(tmp_path, f)
    ag = p["kpis"]["by_agent"]["Jose Alberto Flores Dueñas"]
    assert ag["primera_respuesta"] is not None and ag["respuesta_final"] is not None


def test_el_puntaje_de_calidad_en_texto_tampoco_rompe(tmp_path):
    def f(wb):
        for fila in wb["Calidad Interna - Experts"].iter_rows(min_row=2):
            fila[14].value = "100%"
    p = _construir(tmp_path, f)
    assert p["calidad"] is not None


def test_mean_ignora_lo_que_no_es_numero():
    assert P.mean([90, "97.0%", None, 100]) == 95
    assert P.mean(["x", None]) is None
    assert P.mean([True, 80]) == 80


def test_varias_filas_con_texto_como_en_el_servidor(tmp_path):
    def f(wb):
        for dia in range(1, 6):
            _kpi(wb, 6 if dia == 1 else dia, f"Jose Alberto Flores Dueñas", "Experts/SMB", 97, "97.0%", 40, 20)
    p = _construir(tmp_path, f)
    assert p["kpis"]["csat"]["overall"] is not None


# ---------------------------------------------------------------- módulos de dash_lote y la restricción de PostgreSQL
# En producción dash_lote tiene una restricción (dash_lote_modulo_check, sql/09_dash_lote_modulos_infra.sql en el servidor) con la lista de
# módulos que acepta. SQLite no la tiene, así que una prueba normal no ve un módulo nuevo que PostgreSQL rechazaría.
# Si agregas un módulo nuevo: súmalo aquí Y avisa a Ángel para que lo agregue a la restricción.
MODULOS_ACEPTADOS_EN_POSTGRES = {
    "kpis", "tickets", "calidad", "altas", "campana", "personal", "baja", "cedit", "cbaja", "permiso",
    "adm_fact", "adm_otros", "adm_lic", "adm_asig", "adm_ctr", "agentes_base", "tipificaciones",
}


def test_todos_los_modulos_que_se_escriben_estan_en_la_lista_de_postgres():
    from app.bitacora import admin, fuente
    from app.campanas import conekta, store as cstore
    from app.routers import bitacora as rb
    usados = set(admin.MODULOS) | set(cstore.MODULOS) | set(rb._LOTE_MODULO.values())
    usados |= {fuente.MOD_AGENTES, fuente.MOD_TIPIFS, conekta.MOD_EDIT, conekta.MOD_BAJA}
    faltan = usados - MODULOS_ACEPTADOS_EN_POSTGRES
    assert not faltan, f"Módulos que PostgreSQL rechazaría hasta ampliar dash_lote_modulo_check: {sorted(faltan)}"
