"""Desayuno de Auxiliares: 15 min, una vez al día, solo para quienes entran antes de las 11:00."""
from app.auxiliares import limites
from app.routers import auxiliares as r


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
