"""Parche 19.2.0: «Mis pendientes» y «Mis KPIs» del portal del agente (con datos de ejemplo) quedan ocultos salvo con ?nuevo=1."""
import os

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _html():
    with open(os.path.join(BASE, "app", "frontend", "auxiliares.html"), encoding="utf-8") as f:
        return f.read()


def test_lo_nuevo_esta_oculto_por_omision():
    h = _html()
    assert "window.__AUX_NUEVO=ON;if(ON)return;" in h
    assert "nuevo=1" in h
    # sin el interruptor se quitan el switch, la pestaña, la tarjeta de KPIs y la lista de pendientes
    for pieza in ("a-tksw", "data-vista=kpi", "a-kpis", "a-tk-pen"):
        assert pieza in h


def test_los_bloques_nuevos_no_corren_sin_el_interruptor():
    h = _html()
    assert h.count("if(window.__AUX_NUEVO===false)return;") >= 2


def test_los_contadores_son_pendientes_cerrados_escalados():
    h = _html()
    for t in ("Pendientes al día", "Cerrados", "Siguen escalados"):
        assert t in h


def test_cada_ficha_trae_que_trabajar_y_aporte_al_equipo():
    h = _html()
    for t in ("Qué trabajar", "Lo que sumas", "Lo que restas", "Tu mejor mes", "Tu mes más bajo", "Sin ti, el equipo estaría en"):
        assert t in h
