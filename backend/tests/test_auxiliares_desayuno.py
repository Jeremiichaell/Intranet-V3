"""Desayuno de Auxiliares: 15 min, una vez al día, solo para quienes entran antes de las 11:00."""
import pytest

from app.auxiliares import limites
from app.guardias import retos
from app.guardias import store as gstore
from app.routers import auxiliares as r
from test_asistencia import client  # noqa: F401
from test_guardia import EVID, activa, agente_http, entorno  # noqa: F401  (entorno primero: reloj lo necesita)
from test_auxiliares import NUM, _checada, avanza, reloj  # noqa: F401


def test_limite_de_desayuno_15_min_y_se_suma_en_una_sola_corrida():
    assert limites.LIMITE["des"] == 15 and limites.TEXTO["des"] == "Desayuno" and limites.para_pantalla()["des"]["lim"] == 15
    segs = [{"s": "on", "a": 480, "b": 500}, {"s": "des", "a": 500, "b": 508}, {"s": "on", "a": 508, "b": 520}, {"s": "des", "a": 520, "b": 530}]
    c = [x for x in limites.corridas(segs, 540) if x["estado"] == "des"]
    assert len(c) == 1 and c[0]["usado"] == 18 and c[0]["sobre"] == 3 and not c[0]["abierta"]


def test_desayuno_y_comida_cuentan_aparte():
    segs = [{"s": "des", "a": 500, "b": 510}, {"s": "com", "a": 800, "b": 850}]
    por = {x["estado"]: x for x in limites.corridas(segs, 900)}
    assert por["des"]["usado"] == 10 and por["com"]["usado"] == 50 and por["des"]["limite"] == 15 and por["com"]["limite"] == 60


def test_quien_entra_a_las_11_o_despues_no_tiene_desayuno():
    assert r.desayuno_permitido("08:00–17:00", {}) and r.desayuno_permitido("10:59–19:00", {})
    assert not r.desayuno_permitido("11:00–20:00", {}) and not r.desayuno_permitido("12:30–21:00", {})
    assert not r.desayuno_permitido(None, {"segs": [{"a": 11 * 60 + 5, "b": None}]})        # sin turno: cuenta la hora real en que arrancó
    assert r.desayuno_permitido(None, {}) and r.desayuno_permitido("", {"segs": [{"a": 9 * 60}]})


@pytest.fixture
def con_evidencia(monkeypatch, reloj):
    monkeypatch.delenv("AUXILIARES_HOME_EVIDENCIA", raising=False)
    monkeypatch.setattr(gstore, "ahora", lambda: reloj["v"])
    monkeypatch.setattr(retos, "ASINCRONO", False)
    return reloj


def test_el_agente_pulsa_desayuno_en_site_y_se_activa(reloj):
    activa(); c = agente_http()
    _checada(537)                                                                         # en Site la jornada arranca con su checada del biométrico
    assert c.post("/api/auxiliares/iniciar", json={"modo": "ofi"}).status_code == 200
    y = c.get("/api/auxiliares/yo").json()
    assert y["desayuno_permitido"] is True and y["desayuno_usado"] is False
    r = c.post("/api/auxiliares/estado", json={"estado": "des"})
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "des" and c.get("/api/auxiliares/yo").json()["estado"] == "des"
    avanza(reloj, minutes=10)
    assert c.post("/api/auxiliares/estado", json={"estado": "on"}).status_code == 200
    y = c.get("/api/auxiliares/yo").json()
    assert y["desayuno_usado"] is False                                                       # llevaba 10 de 15 min: todavía puede terminar su desayuno
    assert c.post("/api/auxiliares/estado", json={"estado": "des"}).status_code == 200
    avanza(reloj, minutes=5)
    assert c.post("/api/auxiliares/estado", json={"estado": "on"}).status_code == 200
    assert c.get("/api/auxiliares/yo").json()["desayuno_usado"] is True                       # ya sumó sus 15 min
    r = c.post("/api/auxiliares/estado", json={"estado": "des"})
    assert r.status_code == 409 and "15 minutos" in r.json()["detail"]


def test_un_toque_por_error_en_desayuno_no_lo_gasta(reloj):
    activa(); c = agente_http()
    _checada(537)
    c.post("/api/auxiliares/iniciar", json={"modo": "ofi"})
    assert c.post("/api/auxiliares/estado", json={"estado": "des"}).status_code == 200
    avanza(reloj, seconds=20)
    assert c.post("/api/auxiliares/estado", json={"estado": "on"}).status_code == 200
    y = c.get("/api/auxiliares/yo").json()
    assert y["desayuno_usado"] is False
    assert c.post("/api/auxiliares/estado", json={"estado": "des"}).status_code == 200       # lo puede volver a tomar completo


def test_el_agente_pulsa_desayuno_en_home_y_se_activa(reloj, con_evidencia):
    activa(); c = agente_http()
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home", **EVID}).status_code == 200
    r = c.post("/api/auxiliares/estado", json={"estado": "des"})
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "des"
    avanza(reloj, minutes=10)
    assert c.post("/api/auxiliares/estado", json={"estado": "per"}).status_code == 200      # de desayuno a personal sin atorarse
    assert c.post("/api/auxiliares/estado", json={"estado": "on"}).status_code == 200
