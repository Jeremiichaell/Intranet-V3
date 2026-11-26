"""Asistencia (checadas del biométrico) para las campañas dadas de alta desde el dashboard (parche 18.6).
El token de la API ve a toda la empresa: cada campaña se queda solo con los agentes de su layout y no se mezcla con Conekta."""
import datetime as dt
import os

import fake_asistencia_api as fake
from app.checadas import mapping, store, sync
from tests.test_campanas import AGENTE, CAMP, base, cl, crear  # noqa: F401
from tests.test_checadas import NOW, TODAY, cli, limpio, server  # noqa: F401  (limpio: fixture autouse)
from tests.test_guardia import entorno  # noqa: F401

# 90369 (Janet) existe en la API simulada como persona de «otra área»: aquí se vuelve agente de la campaña nueva.
NUEVA = {**CAMP, "nombre": "Getnet Onboarding"}
FILA = {**AGENTE, "emp": "90369", "nom": "Janet", "pat": "Lara", "mat": "Cora"}


def _crear():
    r = crear(campana=NUEVA, filas=[FILA])
    assert r.status_code == 200, r.text


def test_nums_de_cada_campana_solo_trae_su_gente(base):
    _crear()
    assert set(mapping.nums_de("getnetonboarding")) == {"90369"}
    assert set(mapping.nums_de("conekta")) == {"88514", "44591"}                       # la gente de la campaña nueva no entra a Conekta
    assert mapping.nums_de("getnetonboarding")["90369"] == "Lara Cora Janet"


def test_la_campana_nueva_entra_al_sincronizador(base):
    assert sync.campanas() == ["conekta", "lider"]
    _crear()
    assert sync.campanas() == ["conekta", "getnetonboarding", "lider"]             # y «Liderazgo y administración» (los líderes de las campañas)


def test_el_ciclo_de_la_campana_nueva_guarda_solo_a_sus_agentes(base, server):
    _crear()
    st = sync.run_cycle("getnetonboarding", NOW, cli(server))
    assert st["estado"] == "ok"
    c = store.load_cache("getnetonboarding")
    assert set(c["days"]) == {"90369"}
    raw = open(os.path.join(store.data_dir(), "getnetonboarding.json"), encoding="utf-8").read()
    assert "88514" not in raw and "44591" not in raw and "70001" not in raw                # nada de Conekta ni de otra empresa
    sync.run_cycle("conekta", NOW, cli(server))
    assert set(store.load_cache("conekta")["days"]) == {"88514", "44591"}


def test_campana_sin_agentes_con_numero_no_consulta_la_api(base, server):
    st = sync.run_cycle("getnetonboarding", NOW, cli(server))                                # ni siquiera existe
    assert st["estado"] == "sin_agentes" and "layout" in st["mensaje"] and not fake.S.calls


def test_el_cliente_compartido_no_repite_consultas(base, server):
    _crear()
    c = sync.Compartido(cli(server))
    sync.run_cycle("conekta", NOW, c)
    primera = len(fake.S.calls)
    sync.run_cycle("getnetonboarding", NOW, c)
    assert len(fake.S.calls) == primera                                                       # misma ventana, mismas checadas: se reusó todo
    assert set(store.load_cache("getnetonboarding")["days"]) == {"90369"}


def test_el_endpoint_de_checadas_atiende_la_campana_nueva(base, server):
    _crear()
    sync.run_cycle("getnetonboarding", NOW, cli(server))
    sup = cl("sup@example.com", "Supervisor")
    r = sup.get("/api/checadas/getnetonboarding")
    assert r.status_code == 200, r.text
    nombres = {a["nombre"] for a in r.json()["agentes"]}
    assert nombres == {"Lara Cora Janet"}
    assert sup.get("/api/checadas/inexistente").status_code == 404
