"""Parche 19.1.4: el home office de un agente se mide contra su horario (puede ser retardo) y la asistencia/retardo puesto a mano guarda quién y cuándo."""
import datetime as dt
import os

from app.asistencia import registro, store
from test_parche_18_24 import NOMBRE, NUM, _rec


def _cods(rec, **kw):
    return registro.codigos("conekta", NUM, NOMBRE, "2026-12-14", "2026-12-14", hoy=dt.date(2026, 12, 15), ahora_min=17 * 60, cache=_rec(**rec), ds={"agents": []},
                            hor={"ent": 540, "sal": 1080, "hist": []}, **kw)


def test_home_de_un_agente_conectado_tarde_es_retardo_y_a_tiempo_es_asistencia():
    tarde = _cods({"2026-12-14": {"e": 540 + 25, "i": [], "g": 1, "gd": 1}})
    a_tiempo = _cods({"2026-12-14": {"e": 540 + 10, "i": [], "g": 1, "gd": 1}})
    assert tarde["2026-12-14"]["c"] == "R" and a_tiempo["2026-12-14"]["c"] == "A"
    guardia = _cods({"2026-12-14": {"e": 540 + 25, "i": [], "g": 1}})                                  # guardia de fin de semana: sin retardo
    sup = _cods({"2026-12-14": {"e": 540 + 25, "i": [], "g": 1, "gd": 1, "gop": 1}})                   # supervisor en modo operativo: sin retardo
    assert guardia["2026-12-14"]["c"] == "A" and sup["2026-12-14"]["c"] == "A"


def test_la_asistencia_puesta_a_mano_guarda_quien_y_cuando(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "_path", lambda camp, ext="json": os.path.join(str(tmp_path), f"{camp}.{ext}"))
    ds = {"agents": [{"name": "Ana", "turno": "", "num": "1", "days": {}}], "dates": ["2026-12-14"], "first": "2026-12-14", "last": "2026-12-14", "lastFilled": "2026-12-14", "file": "x", "files": ["x"], "sheet": "", "issues": []}
    guardado = {}
    monkeypatch.setattr(store, "load", lambda camp: ds)
    monkeypatch.setattr(store, "_commit", lambda camp, d, who, ev, info: guardado.update(d))
    store.apply_incidencia("conekta", "Jeremy", ["Ana"], "2026-12-14", "2026-12-14", "AM", None, hoy=dt.date(2026, 12, 15))
    c = guardado["agents"][0]["chg"]["2026-12-14"]
    assert c["p"] == "Jeremy" and c["e"].startswith("20")
    store.apply_incidencia("conekta", "Jeremy", ["Ana"], "2026-12-14", "2026-12-14", "D", None, hoy=dt.date(2026, 12, 15))
    assert "chg" not in guardado["agents"][0]                                                           # otra incidencia: ya no es «puesta a mano»


def test_el_cambio_a_mano_guarda_el_nombre_de_quien_lo_hizo_y_no_su_correo(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "_path", lambda camp, ext="json": os.path.join(str(tmp_path), f"{camp}.{ext}"))
    ds = {"agents": [{"name": "Ana", "turno": "", "num": "1", "days": {}}], "dates": ["2026-12-14"], "first": "2026-12-14", "last": "2026-12-14", "lastFilled": "2026-12-14", "file": "x", "files": ["x"], "sheet": "", "issues": []}
    guardado = {}
    monkeypatch.setattr(store, "load", lambda camp: ds)
    monkeypatch.setattr(store, "_commit", lambda camp, d, who, ev, info: guardado.update(d))
    store.apply_incidencia("conekta", "jeremy.resendiz@grupocsi.com", ["Ana"], "2026-12-14", "2026-12-14", "RM", None, hoy=dt.date(2026, 12, 15), quien_nombre="Jeremy Reséndiz")
    assert guardado["agents"][0]["chg"]["2026-12-14"]["p"] == "Jeremy Reséndiz"
    store.apply_incidencia("conekta", "jeremy.resendiz@grupocsi.com", ["Ana"], "2026-12-14", "2026-12-14", "AM", None, hoy=dt.date(2026, 12, 15))
    assert guardado["agents"][0]["chg"]["2026-12-14"]["p"] == "jeremy.resendiz@grupocsi.com"          # sin nombre en la sesión: el correo


def test_la_ficha_muestra_nombre_y_primer_apellido():
    import os as _os
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    h = open(_os.path.join(base, "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "split(/\\s+/).slice(0, 2).join(' ')" in h and "Cambiada a mano por " in h
