"""Home office entre semana en Auxiliares: foto y ubicación al iniciar, «Finalizar jornada» con evidencia y verificaciones aleatorias con aviso."""
import datetime as dt

import pytest

from app.auxiliares import store as ax
from app.guardias import push, retos
from app.guardias import store as gstore
from test_asistencia import client  # noqa: F401
from test_guardia import EVID, activa, agente_http, entorno  # noqa: F401  (entorno primero: reloj lo necesita)
from test_auxiliares import NUM, avanza, reloj  # noqa: F401  (reloj: fixture autouse del módulo importado)


@pytest.fixture(autouse=True)
def con_evidencia(monkeypatch, reloj):
    """Como en producción: la evidencia de Home está encendida y el reloj de las guardias camina junto con el de Auxiliares."""
    monkeypatch.delenv("AUXILIARES_HOME_EVIDENCIA", raising=False)
    monkeypatch.setattr(gstore, "ahora", lambda: reloj["v"])
    monkeypatch.setattr(retos, "ASINCRONO", False)
    return reloj


def pasa(t, c, minutos):
    for _ in range(int(minutos)):
        avanza(t, minutes=1)
        assert c.post("/api/auxiliares/latido").status_code == 200


def test_home_entre_semana_pide_foto_y_ubicacion_para_iniciar(reloj):
    activa(); c = agente_http()
    r = c.post("/api/auxiliares/iniciar", json={"modo": "home"})
    assert r.status_code == 400 and "foto" in r.json()["detail"]                       # sin evidencia no se abre la jornada
    assert c.get("/api/auxiliares/yo").json()["mod"] is None
    r = c.post("/api/auxiliares/iniciar", json={"modo": "home", **EVID})
    assert r.status_code == 200, r.text
    y = r.json()
    assert y["mod"] == "home" and y["home"]["registro"] is True and y["home"]["entrada"] == "09:00" and y["home"]["cerrada"] is False
    assert "foto" not in str(y) and "lat" not in str(y)                                # la evidencia nunca vuelve al navegador


def test_finalizar_jornada_pide_foto_y_ubicacion_y_no_se_puede_retomar(reloj):
    activa(); c = agente_http()
    c.post("/api/auxiliares/iniciar", json={"modo": "home", **EVID})
    pasa(reloj, c, 30)
    assert c.post("/api/auxiliares/salir").status_code == 409                           # el botón viejo ya no cierra la jornada
    r = c.post("/api/auxiliares/finalizar", json={})
    assert r.status_code == 400 and "foto" in r.json()["detail"]
    r = c.post("/api/auxiliares/finalizar", json=EVID)
    assert r.status_code == 200, r.text
    y = r.json()
    assert y["estado"] == "off" and y["home"]["cerrada"] is True and y["home"]["salida"] == "09:30"
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home", **EVID}).status_code == 409      # ya finalizó: solo su supervisor lo corrige
    assert c.post("/api/auxiliares/finalizar", json=EVID).status_code == 409


def test_el_registro_de_home_es_el_mismo_de_las_guardias(reloj):
    activa(); c = agente_http()
    c.post("/api/auxiliares/iniciar", json={"modo": "home", **EVID})
    r = gstore.del_dia(NUM, reloj["v"])
    assert r["ev_e"] == (True, True) and r["en_turno"] is True
    pasa(reloj, c, 30)
    c.post("/api/auxiliares/finalizar", json=EVID)
    r = gstore.del_dia(NUM, reloj["v"])
    assert r["ev_s"] == (True, True) and r["s"] == 9 * 60 + 30


def test_la_guardia_sigue_siendo_solo_de_fin_de_semana(reloj):
    activa(); c = agente_http()
    r = c.post("/api/guardia/entrada", json=EVID)
    assert r.status_code == 409 and "sábados y domingos" in r.json()["detail"]


def test_site_no_pide_evidencia_pero_home_si_tambien_en_fin_de_semana(reloj, monkeypatch):
    activa(); c = agente_http()
    from test_auxiliares import _checada
    _checada(537)
    assert c.post("/api/auxiliares/iniciar", json={"modo": "ofi"}).status_code == 200            # Site: la checada
    assert gstore.del_dia(NUM, reloj["v"]) is None
    reloj["v"] = dt.datetime(2026, 11, 7, 15, 0)                                                   # sábado: igual que entre semana
    activa("44591", "Luis Gomez"); c2 = agente_http("44591")
    r = c2.post("/api/auxiliares/iniciar", json={"modo": "home"})
    assert r.status_code == 400 and "foto" in r.json()["detail"]
    assert c2.post("/api/auxiliares/iniciar", json={"modo": "home", **EVID}).status_code == 200


def test_en_fin_de_semana_home_es_su_jornada_no_una_guardia(reloj):
    from app.checadas import store as cstore
    from app.routers import checadas as rc
    reloj["v"] = dt.datetime(2026, 11, 7, 15, 0)                                                   # sábado 09:00 CDMX
    activa(); c = agente_http()
    y = c.post("/api/auxiliares/iniciar", json={"modo": "home", **EVID}).json()
    assert y["home"]["registro"] is True and y["home"]["evidencia"] is True and y["fin_de_semana"] is True
    pasa(reloj, c, 120)
    d = rc._con_guardias("conekta", cstore.load_cache("conekta"), {NUM: "Ana María Pérez López"})["days"][NUM]["2026-11-07"]
    assert d["e"] == 540 and d.get("gd") == 1 and d.get("gj") == 1 and d["x"] == 0                 # jornada normal: ni guardia ni extra
    pasa(reloj, c, 30)
    assert c.post("/api/auxiliares/salir").status_code == 409                                       # también aquí se termina con «Finalizar jornada»
    assert c.post("/api/auxiliares/finalizar", json=EVID).status_code == 200
    assert push.url_de("2026-11-07") == "/auxiliares"


def test_una_guardia_vieja_de_fin_de_semana_sigue_siendo_guardia(reloj, monkeypatch):
    """Lo registrado en la pantalla de guardia (antes de este cambio) no se reclasifica: sin días de Auxiliares sigue sin gd."""
    from app.checadas import store as cstore
    from app.routers import checadas as rc
    from test_guardia import a_sabado
    a_sabado(monkeypatch); activa(); c = agente_http()
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200
    d = rc._con_guardias("conekta", cstore.load_cache("conekta"), {NUM: "Ana María Pérez López"})["days"][NUM]["2026-10-31"]
    assert d.get("gd") is None and d["g"] == 1


def test_fin_de_semana_en_site_sale_del_checador(reloj):
    from app.checadas import store as cstore
    from app.routers import checadas as rc
    c = cstore.load_cache("conekta")
    c.setdefault("finde", {})["2026-11-07"] = {"last_id": 3, "p": {NUM: [545, 548, 1100], "44591": [600]}, "cerrado": True}       # sábado
    cstore.save_cache("conekta", c)
    d = rc._con_guardias("conekta", cstore.load_cache("conekta"), {NUM: "Ana", "44591": "Luis"})["days"]
    a = d[NUM]["2026-11-07"]
    assert a["e"] == 545 and a["s"] == 1100 and a["gp"] == 1 and a["gj"] == 1 and a["x"] == 0
    assert d["44591"]["2026-11-07"]["s"] is None


def test_sincronizacion_trae_las_checadas_de_todos_los_sabados_y_domingos(monkeypatch):
    from app.checadas import sync
    assert sync.finde_siempre() is True
    monkeypatch.setenv("ASISTENCIA_API_FINDE_SIEMPRE", "0")
    assert sync.finde_siempre() is False


def test_verificaciones_aleatorias_con_aviso_y_respuesta(reloj, monkeypatch):
    activa(); c = agente_http()
    c.post("/api/auxiliares/iniciar", json={"modo": "home", **EVID})
    due = retos.momento(NUM, "2026-11-03", 1, gstore.del_dia(NUM, reloj["v"]) and reloj["v"])
    # avanza hasta la hora del primer reto: debe aparecer pendiente en la pantalla (60 a 240 min después de la entrada)
    while reloj["v"] < due + dt.timedelta(minutes=1):
        avanza(reloj, minutes=1)
        c.post("/api/auxiliares/latido")
    y = c.get("/api/auxiliares/yo").json()
    assert y["home"]["reto"] and y["home"]["reto"]["k"] == 1 and y["home"]["reto"]["seg"] > 0
    assert c.post("/api/auxiliares/finalizar", json=EVID).status_code == 409                       # primero responde la verificación
    assert c.post("/api/auxiliares/reto", json={}).status_code == 400
    r = c.post("/api/auxiliares/reto", json=EVID)
    assert r.status_code == 200 and r.json()["home"]["reto"] is None
    assert c.post("/api/auxiliares/finalizar", json=EVID).status_code == 200


def test_la_comida_pospone_la_verificacion_y_no_se_puede_salir_con_una_pendiente(reloj):
    activa(); c = agente_http()
    c.post("/api/auxiliares/iniciar", json={"modo": "home", **EVID})
    due = retos.momento(NUM, "2026-11-03", 1, reloj["v"])
    while reloj["v"] < due - dt.timedelta(minutes=5):
        avanza(reloj, minutes=1)
        c.post("/api/auxiliares/latido")
    assert c.post("/api/auxiliares/estado", json={"estado": "com"}).status_code == 200            # sale a comer justo antes de su verificación
    pasa(reloj, c, 30)
    assert c.get("/api/auxiliares/yo").json()["home"]["reto"] is None                              # comiendo no se le pide
    c.post("/api/auxiliares/estado", json={"estado": "on"})
    y = c.get("/api/auxiliares/yo").json()
    assert y["home"]["reto"] is None                                                               # se reprograma 10 min después de que regresa
    pasa(reloj, c, 11)
    y = c.get("/api/auxiliares/yo").json()
    assert y["home"]["reto"] and y["home"]["reto"]["k"] == 1
    r = c.post("/api/auxiliares/estado", json={"estado": "per"})
    assert r.status_code == 409 and "verificación pendiente" in r.json()["detail"]


def test_el_aviso_push_de_la_verificacion_abre_auxiliares_todos_los_dias(monkeypatch):
    assert push.url_de("2026-11-03") == "/auxiliares" and push.url_de("2026-11-07") == "/auxiliares"
    assert "jornada" in push.aviso_reto("11:30", home=True)["cuerpo"] and "guardia" in push.aviso_reto("11:30")["cuerpo"]


def test_home_entre_semana_sustituye_el_biometrico_en_asistencia(reloj):
    from app.checadas import store as cstore
    from app.routers import checadas as rc
    activa(); c = agente_http()
    c.post("/api/auxiliares/iniciar", json={"modo": "home", **EVID})
    pasa(reloj, c, 120)
    cache = rc._con_guardias("conekta", cstore.load_cache("conekta"), {NUM: "Ana María Pérez López"})
    d = cache["days"][NUM]["2026-11-03"]
    assert d["e"] == 540 and d.get("gd") == 1 and d["x"] == 0 and d.get("gen") == 1               # su registro cuenta como su jornada, no como guardia ni extra


def test_auxiliares_se_puede_instalar_en_la_pantalla_de_inicio(reloj):
    r = http_sin_sesion().get("/auxiliares.webmanifest")
    assert r.status_code == 200 and r.json()["start_url"] == "/auxiliares"
    activa(); c = agente_http()
    html = c.get("/auxiliares").text
    assert "/auxiliares.webmanifest" in html and "Finalizar jornada" in html


def http_sin_sesion():
    from test_guardia import http
    return http()
