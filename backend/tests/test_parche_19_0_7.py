"""Parche 19.0.7: horario extemporáneo de agentes (también el mismo día, quita la FI) y modo operativo de Dirección."""
from app.asistencia import extemporaneo, home, store  # noqa: F401
from test_asistencia import client  # noqa: F401
from test_auxiliares import activa, agente_http, avanza, pasa, reloj, _inicia, _sup, D0, NUM  # noqa: F401
from test_guardia import entorno, http  # noqa: F401  (entorno: fixture autouse)
from test_parche_18_28 import NOMBRE, regla  # noqa: F401


def _ext(c, desde="2026-11-03", hasta=None, ini="22:00", fin="23:59", quitar=False, nombres=(NOMBRE,)):
    return c.post("/api/asistencia/conekta/extemporaneo", json={"agentes": list(nombres), "desde": desde, "hasta": hasta or desde, "ini": ini, "fin": fin, "quitar": quitar})


def test_el_supervisor_programa_horario_extemporaneo_el_mismo_dia_y_se_quita_la_fi(regla):
    sup = client("Supervisor")
    assert sup.post("/api/asistencia/conekta/incidencia", json={"agentes": [NOMBRE], "desde": "2026-11-03", "codigo": "FI"}).status_code == 200
    r = _ext(sup)                                                            # son las 4 pm y se le programa a las 10 pm
    assert r.status_code == 200 and r.json()["cambios"] == 1 and r.json()["fi_quitadas"] == 1
    a = [x for x in store.load("conekta")["agents"] if x["name"] == NOMBRE][0]
    assert a["days"].get("2026-11-03") != "FI"
    assert _ext(sup).json()["cambios"] == 0                                  # ya estaba así
    d = extemporaneo.dias_de("conekta", "2026-11-01", {NUM: NOMBRE})
    assert d[(NUM, "2026-11-03")] == {"ini": "22:00", "fin": "23:59", "noct": 119}
    assert _ext(sup, ini="23:00", fin="22:00").status_code == 400            # el fin debe ser posterior
    q = _ext(sup, quitar=True)
    assert q.json()["cambios"] == 1 and extemporaneo.dias_de("conekta", "2026-11-01", {NUM: NOMBRE}) == {}


def test_horas_nocturnas_entre_las_20_y_las_6():
    assert extemporaneo.minutos_nocturnos(19 * 60, 22 * 60) == 120
    assert extemporaneo.minutos_nocturnos(9 * 60, 18 * 60) == 0
    assert extemporaneo.minutos_nocturnos(5 * 60, 7 * 60) == 60
