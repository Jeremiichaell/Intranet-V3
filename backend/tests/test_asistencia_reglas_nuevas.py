"""Reglas de asistencia de 5-nov-2026: vacaciones a 14 días, vacación urgente (VU), retardo a mano (RM) y salida anticipada."""
import datetime as dt

import pytest

from app.asistencia import store
from tests.test_asistencia import clean_store, correo, _sup  # noqa: F401  (fixtures)

HOY = dt.datetime.now(__import__("zoneinfo").ZoneInfo("America/Mexico_City")).date()
URL = "/api/asistencia/conekta/incidencia"


@pytest.fixture(autouse=True)
def catorce(monkeypatch):
    monkeypatch.setattr(store, "VAC_ANTICIPACION_DIAS", 14)


def iso(n):
    return (HOY + dt.timedelta(days=n)).isoformat()


def post(c, **kw):
    return c.post(URL, json={"agentes": ["Ana Pérez"], **kw})


def test_vacaciones_exigen_14_dias_de_anticipacion():
    c = _sup()
    r = post(c, desde=iso(13), codigo="V")
    assert r.status_code == 400 and "14 días" in r.json()["detail"] and "vacación urgente" in r.json()["detail"]
    assert post(c, desde=iso(14), hasta=iso(16), codigo="V").status_code == 200


def test_una_vacacion_ya_registrada_no_se_vuelve_a_juzgar():
    c = _sup()
    assert post(c, desde=iso(14), codigo="V").status_code == 200
    store_mod_hoy_futuro = HOY + dt.timedelta(days=10)                 # pasan 10 días: ahora la fecha queda a 4 días, pero ya estaba registrada como V
    store.apply_incidencia("conekta", "x", ["Ana Pérez"], iso(14), iso(14), "V", hoy=store_mod_hoy_futuro)


def test_vacacion_urgente_pide_motivo_y_es_individual():
    c = _sup()
    assert post(c, desde=iso(1), codigo="VU").status_code == 400
    assert post(c, desde=iso(1), codigo="VU", motivo="  ").status_code == 400
    r = post(c, desde=iso(-3), codigo="VU", motivo="Cita en el IMSS")                          # también fechas pasadas
    assert r.status_code == 200
    a = r.json()["dataset"]["agents"][0]
    assert a["days"][iso(-3)] == "VU" and a["notes"][iso(-3)] == "Cita en el IMSS"
    r = c.post(URL, json={"agentes": ["Ana Pérez", "Luis Gómez"], "desde": iso(1), "codigo": "VU", "motivo": "x"})
    assert r.status_code == 400 and "individual" in r.json()["detail"]


def test_vacaciones_convencionales_no_guardan_motivo():
    c = _sup()
    r = post(c, desde=iso(20), codigo="V", motivo="viaje")
    assert "notes" not in r.json()["dataset"]["agents"][0]


def test_retardo_y_asistencia_a_mano_solo_hoy_o_antes():
    c = _sup()
    for cod in ("RM", "AM"):
        assert post(c, desde=iso(1), codigo=cod).status_code == 400
    r = post(c, desde=iso(-1), codigo="RM")
    assert r.status_code == 200 and r.json()["dataset"]["agents"][0]["days"][iso(-1)] == "RM"
    assert post(c, desde=iso(0), codigo="AM").status_code == 200


def test_el_excel_acepta_los_codigos_nuevos():
    from app.asistencia import parser
    assert parser._CODE_MAP["VU"] == "VU" and parser._CODE_MAP["RM"] == "RM"


def test_correo_con_etiquetas_nuevas(correo):
    c = _sup()
    post(c, desde=iso(-1), codigo="VU", motivo="IMSS")
    assert "Vacación urgente" in correo.sent[0]["Subject"]
    post(c, desde=iso(-2), codigo="RM")
    assert "Retardo puesto a mano" in correo.sent[1]["Subject"]


def test_salida_anticipada_se_guarda_sin_cambiar_el_dia_y_avisa(correo):
    c = _sup()
    post(c, desde=iso(-1), codigo="AM")
    n = len(correo.sent)
    body = {"agente": "Ana Pérez", "fecha": iso(-1), "hora_s": "15:30", "motivo": "Cita médica", "horario": "09:00–18:00"}
    r = c.post("/api/asistencia/conekta/salida-anticipada", json=body)
    assert r.status_code == 200
    a = r.json()["dataset"]["agents"][0]
    assert a["days"][iso(-1)] == "AM" and a["sa"][iso(-1)]["hs"] == "15:30" and a["sa"][iso(-1)]["motivo"] == "Cita médica"
    assert len(correo.sent) == n + 1
    m = correo.sent[-1]
    d = HOY - dt.timedelta(days=1)
    assert m["Subject"] == f"Salida anticipada · Ana Pérez · {d.day:02d}/{d.month:02d}/{d.year}"
    assert "ramses.sanchez@grupocsi.com" in m["To"] and "jeremy.resendiz@grupocsi.com" in m["To"]
    txt = m.get_body(("plain",)).get_content()
    assert "Hora de salida: 15:30 h" in txt and "Motivo: Cita médica" in txt and "Horario: 09:00–18:00" in txt
    # lo mismo otra vez: ni se guarda ni se avisa
    c.post("/api/asistencia/conekta/salida-anticipada", json=body)
    assert len(correo.sent) == n + 1
    # quitar: sin correo
    r = c.post("/api/asistencia/conekta/salida-anticipada", json={**body, "quitar": True})
    assert "sa" not in r.json()["dataset"]["agents"][0] and len(correo.sent) == n + 1


def test_salida_anticipada_validaciones():
    c = _sup()
    post(c, desde=iso(-1), codigo="AM")
    base = {"agente": "Ana Pérez", "fecha": iso(-1), "hora_s": "15:30", "motivo": "x"}
    U = "/api/asistencia/conekta/salida-anticipada"
    assert c.post(U, json={**base, "motivo": ""}).status_code == 400
    assert c.post(U, json={**base, "hora_s": None}).status_code == 400
    assert c.post(U, json={**base, "hora_s": "25:00"}).status_code == 400
    assert c.post(U, json={**base, "fecha": iso(1)}).status_code == 400
    assert c.post(U, json={**base, "agente": "Nadie"}).status_code == 400


def test_la_nota_sobrevive_a_un_excel_nuevo():
    from app.asistencia import parser
    old = {"agents": [{"name": "Ana", "days": {"2026-10-01": "A"}, "sa": {"2026-10-01": {"hs": "15:00"}}}], "dates": ["2026-10-01"], "first": "2026-10-01", "last": "2026-10-01", "lastFilled": "2026-10-01", "file": "a"}
    new = {"agents": [{"name": "Ana", "days": {"2026-10-02": "A"}}], "dates": ["2026-10-02"], "first": "2026-10-02", "last": "2026-10-02", "lastFilled": "2026-10-02", "file": "b"}
    assert parser.merge_datasets(old, new)["agents"][0]["sa"]["2026-10-01"]["hs"] == "15:00"
