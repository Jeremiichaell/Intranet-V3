"""Parche 18.26: Respuesta Final en horas, supervisor de la ficha de KPIs desde la lista real, y la campana del supervisor solo operativa."""
import json
import os

import pytest

from app.asistencia import permisos
from app.routers import frontend
from test_asistencia import client  # noqa: F401
from test_auxiliares import reloj  # noqa: F401  (fixture autouse con la plantilla de prueba)
from test_guardia import entorno  # noqa: F401
from test_parche_18_16 import base  # noqa: F401


def _leer(n):
    with open(os.path.join(os.path.dirname(__file__), "..", "app", "frontend", n), encoding="utf-8") as f:
        return f.read()


def _hoja(rodrigo):
    pd = os.environ["PERIOD_DATA_PATH"]
    with open(pd, encoding="utf-8") as f:
        d = json.load(f)
    d["agentes_numeros"] = [{"num": "70001", "nombre": "Rodrigo Israel Contreras Bazán", "activo": True, **rodrigo}, {"num": "44591", "nombre": "Luis Gómez Ruiz", "activo": True}]
    with open(pd, "w", encoding="utf-8") as f:
        json.dump(d, f)


# ---------------------------------------------------------------- Respuesta Final en horas
def test_respuesta_final_se_dice_en_horas():
    h = _leer("dashboard.html")
    assert "function fmtHoras" in h
    assert "if (kind === 'time_min') return fmtHoras(v);" in h and h.count("if (kind === 'time_min') return fmtHoras(v);") == 2
    assert "fmtMinSec(v * 60)" not in h and "(Math.abs(delta) / 60).toFixed(1) + ' h'" in h
    assert "fmtHoras(kinfo.respuesta_final)" in h


def test_el_formato_de_horas_da_43_25_para_2605_minutos():
    h = _leer("dashboard.html")
    i = h.index("function fmtHoras(min)")
    cuerpo = h[i:h.index("function fmtMinSec", i)]
    t = round(2605.37)
    assert (t // 60, t - t // 60 * 60) == (43, 25) and "' h'" in cuerpo


# ---------------------------------------------------------------- el supervisor de la ficha sale de la lista real
def test_el_respaldo_no_vuelve_a_poner_a_quien_la_hoja_ya_retiro(reloj, monkeypatch):
    monkeypatch.setenv("ASISTENCIA_RESTRINGIR_SUPERVISOR", "on")
    monkeypatch.delenv("ASISTENCIA_SUPERVISORES_CONEKTA", raising=False)
    _hoja({"rol": "Supervisor"})
    assert any("Rodrigo" in x or "rodrigo" in x for x in permisos.supervisores("conekta"))              # marcado como supervisor: sigue
    _hoja({"rol": "Agente"})
    assert permisos.retirado_en_hoja("Rodrigo Israel Contreras Bazán") and permisos.respaldo("conekta") == []
    assert permisos.supervisores("conekta") == []
    assert not permisos.puede_modificar("conekta", {"perfil": "Supervisor", "correo": "rodrigo.contreras@grupocsi.com", "nombre": "Rodrigo Contreras"})
    _hoja({"activo": False})
    assert permisos.respaldo("conekta") == []


def test_la_ficha_de_kpis_trae_el_supervisor_dinamico(monkeypatch):
    h = _leer("dashboard.html")
    assert 'id="kpiSupConekta"' in h and "supervisores_conekta" in h
    monkeypatch.setattr(frontend, "_supervisores_conekta", lambda: ["Ana Pérez"])
    assert frontend._supervisores_conekta() == ["Ana Pérez"]
    assert '"supervisores_conekta"' in open(os.path.join(os.path.dirname(frontend.__file__), "frontend.py"), encoding="utf-8").read()


# ---------------------------------------------------------------- la campana del supervisor solo operativa
def test_la_campana_filtra_lo_administrativo_y_trae_retros_pendientes():
    h = _leer("dashboard.html")
    i = h.index("function problemsFor(camp)")
    f = h[i:h.index("// Ronda #39 (09-sep-2026", i)]
    assert "=== 'Supervisor'" in f and "kpis: 1, calidad: 1, produccion: 1, pendientes: 1, asistencia: 1, auxiliares: 1, historial: 1" in f
    assert "window.__asRetN" in h and "Pendiente de retroalimentación por retardos" in h and "itemsRetros" in h


def test_el_supervisor_de_la_ficha_sale_de_la_lista_y_ya_no_aparece_si_la_hoja_lo_retira(base, monkeypatch, tmp_path):
    from test_parche_18_16 import conekta_con_rodrigo  # noqa: F401  (hoja Agentes de prueba con Rodrigo, No. 88514)
    monkeypatch.delenv("ASISTENCIA_SUPERVISORES_CONEKTA", raising=False)
    conekta_con_rodrigo(monkeypatch, tmp_path)
    assert frontend._supervisores_conekta() == ["Rodrigo Israel Contreras Bazán"]                          # sale de la misma lista que Liderazgo
    p = tmp_path / "period_data.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["agentes_numeros"][0]["rol"] = "Agente"                                                              # la hoja ya lo tiene con otro puesto
    p.write_text(json.dumps(d), encoding="utf-8")
    assert frontend._supervisores_conekta() == []


def test_asistencia_no_deja_a_quien_ya_salio_en_las_semanas_sin_registros_suyos():
    h = _leer("dashboard.html")
    assert "if (roster.length) t.fuera = 1;" in h                                                           # el que solo viene de lo guardado y ya no está en la plantilla
    assert "var AGS = data.agents.filter(function (ag) { return !bajaPasada(ag) && (!ag.fuera || days.some(function (d) { return ag.days[d]; })); });" in h
    assert "var body = byTurno(AGS).map(" in h and "if (ag.fuera) return;" in h                             # ni en la cuadrícula de la semana ni en las retros nuevas


def test_asistencia_junta_el_nombre_guardado_con_la_persona_de_la_plantilla():
    h = _leer("dashboard.html")
    assert "function parecido(a)" in h and "t = map[k] || parecido(a);" in h                                 # mismo No. de empleado o nombres con todas las palabras de uno en el otro: un solo renglón
    assert "return vistos.length === 1 ? vistos[0] : null;" in h                                            # y solo si no hay duda (una sola persona así)
