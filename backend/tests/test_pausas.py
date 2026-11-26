"""Pruebas de comida y tiempo personal durante la guardia de fin de semana (app/guardias/pausas.py) y su relación con las verificaciones."""
import datetime as dt

import pytest

from app.guardias import pausas, retos
from app.guardias import store as gstore
from test_guardia import (EVID, PID, SAB, _correos, _en, _entra, _supervisor, a_sabado, activa, agente_http, entorno, http)  # noqa: F401  (entorno: fixture autouse)

NUM = "88514"
FECHA = "2026-10-31"


def _dia(monkeypatch=None):
    ags = _supervisor().get("/api/checadas/conekta").json()["agentes"]
    return next(a for a in ags if a["num"] == PID(NUM))["dias"][FECHA]


def _pz(c, accion, tipo):
    return c.post(f"/api/guardia/pausa/{accion}", json={"tipo": tipo})


def _due1_min():
    return int((retos.momento(NUM, FECHA, 1, SAB) - SAB).total_seconds() // 60)


def test_comida_una_sola_vez_y_personal_las_veces_que_haga_falta(monkeypatch):
    c = _entra(monkeypatch)
    assert c.get("/api/guardia/estado").json()["pausas"]["comida"]["estado"] == "idle"
    _en(monkeypatch, c, 20)
    e = _pz(c, "iniciar", "comida").json()
    assert e["pausas"]["comida"]["estado"] == "run"
    assert _pz(c, "iniciar", "comida").status_code == 409                          # ya está en una pausa
    r = _pz(c, "iniciar", "personal")
    assert r.status_code == 409 and "en curso" in r.json()["detail"]               # una pausa a la vez
    _en(monkeypatch, c, 45)
    e = _pz(c, "terminar", "comida").json()
    assert e["pausas"]["comida"]["estado"] == "done" and e["pausas"]["comida"]["seg"] == 25 * 60
    r = _pz(c, "iniciar", "comida")
    assert r.status_code == 409 and "ya quedó registrada" in r.json()["detail"]    # la comida no se repite
    for ini in (50, 60):                                                            # personal: dos veces de 3 y 5 minutos
        _en(monkeypatch, c, ini)
        assert _pz(c, "iniciar", "personal").status_code == 200
        _en(monkeypatch, c, ini + (3 if ini == 50 else 5))
        e = _pz(c, "terminar", "personal").json()
    assert e["pausas"]["personal"] == {"en": False, "seg": 0, "n": 2, "min": 8}
    assert _pz(c, "terminar", "personal").status_code == 409                       # no hay nada en curso


def test_el_dash_ve_comida_y_personal_y_las_horas_no_cambian(monkeypatch):
    c = _entra(monkeypatch)
    _en(monkeypatch, c, 10)
    _pz(c, "iniciar", "comida")
    _en(monkeypatch, c, 40)
    _pz(c, "terminar", "comida")
    _en(monkeypatch, c, 50)
    _pz(c, "iniciar", "personal")
    _en(monkeypatch, c, 54)
    _pz(c, "terminar", "personal")
    d = _dia()
    assert d["gpa"]["c"] == "done" and d["gpa"]["cm"] == 30 and d["gpa"]["pn"] == 1 and d["gpa"]["pm"] == 4 and d["gpa"]["al"] == []
    a_sabado(monkeypatch, SAB + dt.timedelta(minutes=55))
    assert c.post("/api/guardia/salida", json=EVID).status_code == 200
    assert gstore.del_dia(NUM, SAB + dt.timedelta(minutes=56))["min"] == 0           # 55 min − 1 h fija de comida: igual que sin pausas (ver store.horas_min)
    d = _dia()
    assert d["j"] == 55                                                               # la jornada son 55 min; el tiempo real de comida no se descuenta


def test_no_se_puede_salir_a_pausa_con_una_verificacion_pendiente(monkeypatch):
    _correos(monkeypatch)
    c = _entra(monkeypatch)
    assert _en(monkeypatch, c, _due1_min() + 2)["reto"]
    r = _pz(c, "iniciar", "personal")
    assert r.status_code == 409 and "verificación pendiente" in r.json()["detail"]
    assert c.post("/api/guardia/reto", json=EVID).status_code == 200
    assert _pz(c, "iniciar", "personal").status_code == 200


def test_un_reto_que_cae_en_la_pausa_se_pospone_hasta_diez_minutos_despues_de_regresar(monkeypatch):
    correos = _correos(monkeypatch)
    c = _entra(monkeypatch)
    m = _due1_min()
    _en(monkeypatch, c, m - 10)
    assert _pz(c, "iniciar", "comida").status_code == 200
    e = _en(monkeypatch, c, m + 5)                                                  # el reto "tocaba" durante la comida
    assert e["reto"] is None and e["pausas"]["dif"] is True
    assert _pz(c, "terminar", "comida").status_code == 200
    assert _en(monkeypatch, c, m + 14)["reto"] is None                              # aún no pasan 10 min desde que regresó
    e = _en(monkeypatch, c, m + 16)
    assert e["reto"] and e["reto"]["k"] == 1                                        # ya le toca
    assert c.post("/api/guardia/reto", json=EVID).status_code == 200
    assert correos == []                                                            # no hubo falta: no se avisa a nadie
    assert _dia()["gret"]["ok"] == 1


def test_si_no_responde_el_reto_pospuesto_se_marca_sin_respuesta(monkeypatch):
    correos = _correos(monkeypatch)
    c = _entra(monkeypatch)
    m = _due1_min()
    _en(monkeypatch, c, m - 3)
    _pz(c, "iniciar", "personal")
    _en(monkeypatch, c, m + 2)
    _pz(c, "terminar", "personal")
    _en(monkeypatch, c, m + 13)                                                     # le sale (m+2+10 = m+12) y no responde
    _en(monkeypatch, c, m + 30)
    assert len(correos) == 1 and "no respondió" in correos[0]["subject"]


def test_terminar_la_jornada_con_una_pausa_abierta_la_cierra_sin_cierre(monkeypatch):
    c = _entra(monkeypatch)
    _en(monkeypatch, c, 30)
    _pz(c, "iniciar", "personal")
    _en(monkeypatch, c, 33)
    assert c.post("/api/guardia/salida", json=EVID).status_code == 200
    d = _dia()["gpa"]
    assert d["en"] is None and d["sc"] is True and d["pn"] == 1 and d["pm"] == 3


def test_excesos_se_marcan_en_el_dash_pero_no_bloquean(monkeypatch):
    c = _entra(monkeypatch)
    _en(monkeypatch, c, 20)
    _pz(c, "iniciar", "comida")
    _en(monkeypatch, c, 90)                                                         # 70 min de comida
    assert _pz(c, "terminar", "comida").status_code == 200
    d = _dia()["gpa"]
    assert d["cm"] == 70 and "comida" in d["al"]
    # personal: una de 16 minutos seguidos
    r = _en(monkeypatch, c, 95)
    if r["reto"]:
        assert c.post("/api/guardia/reto", json=EVID).status_code == 200
    assert _pz(c, "iniciar", "personal").status_code == 200
    _en(monkeypatch, c, 111)
    assert _pz(c, "terminar", "personal").status_code == 200
    assert "personal" in _dia()["gpa"]["al"]


def test_personal_acumulado_sobre_45_minutos_se_marca(monkeypatch):
    c = _entra(monkeypatch)
    t = 5
    for _ in range(4):                                                              # 4 veces de 12 min = 48 min, ninguna pasa de 15
        _en(monkeypatch, c, t)
        r = c.post("/api/guardia/latido").json()
        if r["reto"]:
            assert c.post("/api/guardia/reto", json=EVID).status_code == 200
        assert _pz(c, "iniciar", "personal").status_code == 200
        _en(monkeypatch, c, t + 12)
        assert _pz(c, "terminar", "personal").status_code == 200
        t += 14
    assert _dia()["gpa"]["al"] == ["personal_total"]


def test_sin_entrada_no_hay_pausas_y_se_puede_apagar(monkeypatch):
    activa(NUM, "Ana Perez")
    a_sabado(monkeypatch)
    c = agente_http(NUM)
    r = _pz(c, "iniciar", "comida")
    assert r.status_code == 409 and "registra tu entrada" in r.json()["detail"]
    assert c.get("/api/guardia/estado").json()["pausas"] is None
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200
    assert c.get("/api/guardia/estado").json()["pausas"]["comida"]["estado"] == "idle"
    monkeypatch.setenv("GUARDIA_PAUSAS", "off")
    assert c.get("/api/guardia/estado").json()["pausas"] is None
    assert _pz(c, "iniciar", "comida").status_code == 409
    assert _pz(c, "iniciar", "otra").status_code == 409
    assert _pz(c, "iniciar2", "comida").status_code == 404


def test_pestana_cerrada_durante_la_comida_la_jornada_se_retoma(monkeypatch):
    c = _entra(monkeypatch)
    _en(monkeypatch, c, 20)
    _pz(c, "iniciar", "comida")
    a_sabado(monkeypatch, SAB + dt.timedelta(minutes=70))                           # 50 min sin latidos (cerró la pestaña)
    e = c.get("/api/guardia/estado").json()
    assert e["estado"] == "en_turno" and e["pausas"]["comida"]["estado"] == "run" and e["pausas"]["comida"]["seg"] == 50 * 60
    assert _dia()["gen"] == 1                                                       # el dash la ve "en guardia", no "sin salida"
    assert _pz(c, "terminar", "comida").status_code == 200


def test_sin_pausa_y_sin_latidos_la_jornada_sigue_venciendo(monkeypatch):
    c = _entra(monkeypatch)
    _en(monkeypatch, c, 20)
    a_sabado(monkeypatch, SAB + dt.timedelta(minutes=70))
    assert c.get("/api/guardia/estado").json()["estado"] == "vencida"                # sin pausa abierta nada cambia


def test_comida_abandonada_mas_de_dos_horas_queda_sin_cierre(monkeypatch):
    c = _entra(monkeypatch)
    _en(monkeypatch, c, 20)
    _pz(c, "iniciar", "comida")
    a_sabado(monkeypatch, SAB + dt.timedelta(minutes=20 + 150))
    d = gstore.del_dia(NUM, SAB + dt.timedelta(minutes=170))
    assert d["pausas"]["sc"] is True and d["pausas"]["en"] is None and d["estimada"] is True


def test_borrar_el_registro_borra_sus_pausas(monkeypatch):
    c = _entra(monkeypatch)
    _en(monkeypatch, c, 10)
    _pz(c, "iniciar", "personal")
    _pz(c, "terminar", "personal")
    with gstore.sesion() as s:
        assert s.query(gstore.Pausa).count() == 1
    assert gstore.eliminar_registro(NUM, FECHA) == 1
    with gstore.sesion() as s:
        assert s.query(gstore.Pausa).count() == 0


def test_diferir_encadena_pausas_seguidas():
    t = dt.datetime(2026, 10, 31, 18, 0)
    m = lambda x: t + dt.timedelta(minutes=x)   # noqa: E731
    assert pausas.diferir(m(5), [(m(0), m(10))]) == m(20)                          # cae dentro: fin + 10
    assert pausas.diferir(m(5), [(m(0), None)]) is None                            # la pausa sigue en curso
    assert pausas.diferir(m(5), [(m(0), m(10)), (m(18), m(25))]) == m(35)          # al regresar cae en otra pausa: se encadena
    assert pausas.diferir(m(30), [(m(0), m(10))]) == m(30)                         # fuera de toda pausa: no se mueve
