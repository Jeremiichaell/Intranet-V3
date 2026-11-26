"""Casa u oficina (3-nov-2026): el agente dice dónde trabaja; «oficina» solo se confirma con su checada del biométrico; «casa» sigue exigiendo foto y ubicación."""
import datetime as dt
import json

import pytest

from app.asistencia import store as astore
from app.checadas import store as cstore
from app.guardias import modalidad, store as gstore, vigilancia
from app.routers import checadas as rc
from test_asistencia import clean_store, client  # noqa: F401  (clean_store: fixture autouse)
from test_guardia import EVID, SAB, _correos, _entra, a_sabado, activa, agente_http, entorno, http  # noqa: F401  (entorno: fixture autouse)

NUM = "88514"
F = "2026-10-31"


def _checada(minutos=545, fecha=F, num=NUM):
    c = cstore.load_cache("conekta")
    c["finde"] = {fecha: {"last_id": 1, "p": {num: [minutos]}, "cerrado": False}}
    cstore.save_cache("conekta", c)


def _http_sabado(monkeypatch):
    activa()
    a_sabado(monkeypatch, dt.datetime(2026, 10, 31, 15, 0))
    return agente_http()


def test_sin_elegir_no_hay_modalidad_y_el_registro_de_siempre_sigue_funcionando(monkeypatch):
    c = _http_sabado(monkeypatch)
    assert c.get("/api/guardia/estado").json()["modalidad"] == {"valor": None, "hora": None}
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200                    # compatibilidad: quien no elige se trata como casa


def test_casa_permite_registrar_entrada(monkeypatch):
    c = _http_sabado(monkeypatch)
    r = c.post("/api/guardia/modalidad", json={"modo": "casa"})
    assert r.status_code == 200 and r.json()["modalidad"]["valor"] == "casa"
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200


def test_modo_invalido(monkeypatch):
    c = _http_sabado(monkeypatch)
    assert c.post("/api/guardia/modalidad", json={"modo": "playa"}).status_code == 409


def test_oficina_sin_checada_queda_pendiente_y_pide_el_dia_al_checador(monkeypatch):
    c = _http_sabado(monkeypatch)
    r = c.post("/api/guardia/modalidad", json={"modo": "oficina"}).json()
    assert r["modalidad"]["valor"] == "pendiente"
    assert modalidad.fechas_pendientes("2026-10-30") == {F}                                  # el sincronizador trae las checadas crudas de ese día
    assert modalidad.oficina_de(F) == set()
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200                      # pendiente no es oficina: la foto sigue permitida (puede cambiar a casa)


def test_oficina_se_confirma_cuando_aparece_la_checada_y_ya_no_deja_foto(monkeypatch):
    c = _http_sabado(monkeypatch)
    c.post("/api/guardia/modalidad", json={"modo": "oficina"})
    _checada(545)
    e = c.get("/api/guardia/estado").json()
    assert e["modalidad"] == {"valor": "oficina", "hora": "09:05"} and e["estado"] == "sin_registro"
    assert modalidad.oficina_de(F) == {NUM}
    r = c.post("/api/guardia/entrada", json=EVID)
    assert r.status_code == 409 and "oficina" in r.json()["detail"]
    assert c.post("/api/guardia/modalidad", json={"modo": "casa"}).status_code == 409        # ya confirmó presencia: no cambia a casa por su cuenta


def test_oficina_con_checada_ya_existente_se_confirma_al_momento(monkeypatch):
    c = _http_sabado(monkeypatch)
    _checada(560)
    r = c.post("/api/guardia/modalidad", json={"modo": "oficina"}).json()
    assert r["modalidad"] == {"valor": "oficina", "hora": "09:20"}


def test_quien_ya_registro_entrada_desde_casa_no_puede_pasar_a_oficina(monkeypatch):
    c = _http_sabado(monkeypatch)
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200
    _checada(545)
    r = c.post("/api/guardia/modalidad", json={"modo": "oficina"})
    assert r.status_code == 409 and "casa" in r.json()["detail"]


def test_la_checada_de_otra_persona_u_otro_dia_no_confirma(monkeypatch):
    c = _http_sabado(monkeypatch)
    _checada(545, num="99999")
    assert c.post("/api/guardia/modalidad", json={"modo": "oficina"}).json()["modalidad"]["valor"] == "pendiente"
    _checada(545, fecha="2026-10-24")
    assert c.get("/api/guardia/estado").json()["modalidad"]["valor"] == "pendiente"


def test_pendiente_puede_cambiar_a_casa(monkeypatch):
    c = _http_sabado(monkeypatch)
    c.post("/api/guardia/modalidad", json={"modo": "oficina"})
    assert c.post("/api/guardia/modalidad", json={"modo": "casa"}).json()["modalidad"]["valor"] == "casa"
    assert modalidad.fechas_pendientes("2026-10-30") == set()


def test_la_eleccion_es_por_agente_y_por_dia(monkeypatch):
    c = _http_sabado(monkeypatch)
    c.post("/api/guardia/modalidad", json={"modo": "casa"})
    assert modalidad.de_dia(NUM, F) == "casa" and modalidad.de_dia("11111", F) is None and modalidad.de_dia(NUM, "2026-11-01") is None


# ---------------------------------------------------------------- dash y vigilancia
def _marca_g(inicio="09:00", fin="15:00", cod="G"):
    astore.apply_incidencia("conekta", "sup@x.com", ["Ana Pérez"], F, F, cod, None, None, inicio, fin)
    ds = astore.load("conekta")
    for a in ds["agents"]:
        if a["name"] == "Ana Pérez":
            a["num"] = NUM
    astore._atomic_write(astore._path("conekta", "json"), json.dumps(ds))


def test_una_g_con_oficina_confirmada_se_lee_como_presencial_en_el_dash(monkeypatch):
    c = _http_sabado(monkeypatch)
    _marca_g()
    _checada(545)
    c.post("/api/guardia/modalidad", json={"modo": "oficina"})
    nums = {NUM: "Ana Pérez"}
    gp = rc._gp_registros("conekta", cstore.load_cache("conekta"), nums)
    assert gp[(NUM, F)]["gp"] == 1 and gp[(NUM, F)]["dec"] == 1 and gp[(NUM, F)]["e"] == 545


def test_una_g_sin_oficina_no_se_lee_como_presencial(monkeypatch):
    _http_sabado(monkeypatch)
    _marca_g()
    _checada(545)
    assert rc._gp_registros("conekta", cstore.load_cache("conekta"), {NUM: "Ana Pérez"}) == {}


def test_la_vigilancia_trata_a_quien_confirmo_oficina_como_presencial(monkeypatch):
    c = _http_sabado(monkeypatch)
    _marca_g()
    assert [g["gp"] for g in vigilancia.programadas(F)] == [False]
    _checada(545)
    c.post("/api/guardia/modalidad", json={"modo": "oficina"})
    assert [g["gp"] for g in vigilancia.programadas(F)] == [True]


def test_el_front_pregunta_casa_u_oficina_y_el_dash_reconoce_dec():
    import pathlib
    base = pathlib.Path(__file__).resolve().parents[1] / "app" / "frontend"
    g = (base / "guardia.html").read_text(encoding="utf-8")
    assert "¿Dónde trabajas hoy?" in g and "/api/guardia/modalidad" in g and "function vistaModo(" in g
    d = (base / "dashboard.html").read_text(encoding="utf-8")
    assert "p.dec ?" in d and "Registrada por" in d and "(cod === 'GP' ? gx.gp" not in d      # la guardia (G o GP) cuenta con checador o con plataforma


# ---------------------------------------------------------------- sincronización: el día se pide al checador aunque no haya GP
import fake_asistencia_api as fake  # noqa: E402
from app.checadas import sync  # noqa: E402
from test_checadas import cli, limpio, server  # noqa: E402,F401  (limpio: autouse; server: API simulada)


def test_la_eleccion_pendiente_hace_que_el_sabado_sin_gp_traiga_las_checadas(monkeypatch, server):
    c = _http_sabado(monkeypatch)
    fake.S.punches = [(1, NUM, f"{F}T09:05:00")]
    ahora = dt.datetime.fromisoformat(F).replace(hour=12, tzinfo=sync.TZ)
    st = sync.run_cycle("conekta", ahora, cli(server))
    assert st["estado"] == "fuera_de_horario"                                                # sin GP ni elección: sábado cerrado, no se llama a la API
    c.post("/api/guardia/modalidad", json={"modo": "oficina"})
    st = sync.run_cycle("conekta", ahora, cli(server))
    assert st["estado"] == "ok", st
    assert cstore.load_cache("conekta")["finde"][F]["p"][NUM] == [545]
    assert c.get("/api/guardia/estado").json()["modalidad"] == {"valor": "oficina", "hora": "09:05"}
