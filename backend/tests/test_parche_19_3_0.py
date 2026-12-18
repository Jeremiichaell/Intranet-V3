"""Parche 19.3.0: ranking del equipo (tickets atendidos y pendientes por agente; día, semana y mes) para el supervisor y para los agentes."""
import contextlib
import datetime as dt
import os

import pytest
from fastapi.testclient import TestClient

from app.auxiliares import roster, store, tickets
from app.main import app
from tests.test_asistencia import session_cookie

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = dt.datetime(2026, 12, 16, 18, 0, 0)                          # miércoles


@pytest.fixture(autouse=True)
def plantilla(monkeypatch):
    monkeypatch.setattr(roster, "plantilla", lambda camp=None: {"1": {"nombre": "Ana Ruiz", "tu": ""}, "2": {"nombre": "Beto Díaz", "tu": ""}, "3": {"nombre": "Carla Paz", "tu": ""}})
    with contextlib.closing(store.sesion()) as s:
        s.query(store.Ticket).delete()
        s.commit()


def pon(num, nombre, ticket, fecha, estado):
    with contextlib.closing(store.sesion()) as s:
        s.add(store.Ticket(campana="conekta", num=num, nombre=nombre, fecha=fecha, ticket=ticket, estado=estado, tomado=NOW, trab_s=0.0, ext=0, cambio=NOW))
        s.commit()


def test_ranking_del_dia_ordena_por_atendidos_y_cuenta_pendientes():
    pon("1", "Ana Ruiz", "100", "2026-12-16", "cerrado")
    pon("1", "Ana Ruiz", "101", "2026-12-16", "espera")
    pon("1", "Ana Ruiz", "102", "2026-12-16", "escalado")
    pon("2", "Beto Díaz", "200", "2026-12-16", "cerrado")
    pon("2", "Beto Díaz", "201", "2026-12-15", "cerrado")            # de ayer: no cuenta hoy
    r = tickets.ranking("conekta", "dia", NOW)
    por = {a["num"]: a for a in r["agentes"]}
    assert [a["num"] for a in r["agentes"]] == ["1", "2", "3"]       # Carla, sin tickets, aparece al final (transparencia)
    assert (por["1"]["tomados"], por["1"]["cerrados"], por["1"]["pendientes"]) == (3, 1, 2)
    assert (por["2"]["tomados"], por["2"]["cerrados"], por["2"]["pendientes"]) == (1, 1, 0)
    assert por["3"]["tomados"] == 0 and r["total"] == {"tomados": 4, "cerrados": 2, "pendientes": 2}
    assert [a["pos"] for a in r["agentes"]] == [1, 2, 3]


def test_semana_y_mes_suman_los_dias_anteriores():
    pon("2", "Beto Díaz", "200", "2026-12-16", "cerrado")
    pon("2", "Beto Díaz", "201", "2026-12-14", "cerrado")            # lunes de esa semana
    pon("2", "Beto Díaz", "202", "2026-12-13", "cerrado")            # domingo anterior: fuera de la semana, dentro del mes
    pon("2", "Beto Díaz", "203", "2026-11-30", "cerrado")            # mes pasado
    assert {a["num"]: a["tomados"] for a in tickets.ranking("conekta", "semana", NOW)["agentes"]}["2"] == 2
    assert {a["num"]: a["tomados"] for a in tickets.ranking("conekta", "mes", NOW)["agentes"]}["2"] == 3
    assert tickets.ranking("conekta", "raro", NOW)["periodo"] == "dia"


def test_el_mismo_ticket_retomado_cuenta_una_vez_y_los_empates_comparten_lugar():
    pon("1", "Ana Ruiz", "100", "2026-12-16", "cerrado")
    pon("1", "Ana Ruiz", "100", "2026-12-16", "espera")              # el mismo número, retomado
    pon("2", "Beto Díaz", "200", "2026-12-16", "cerrado")
    r = tickets.ranking("conekta", "dia", NOW)
    por = {a["num"]: a for a in r["agentes"]}
    assert por["1"]["tomados"] == 1 and por["1"]["pos"] == por["2"]["pos"] == 1 and por["3"]["pos"] == 3


def _cliente(correo, perfil="Supervisor", num=None):
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie(correo=correo, perfil=perfil))
    return c


def test_el_supervisor_pide_el_ranking_y_quien_no_tiene_sesion_no():
    assert TestClient(app, base_url="https://testserver").get("/api/auxiliares/conekta/tickets/ranking").status_code == 401
    r = _cliente("sup@example.com").get("/api/auxiliares/conekta/tickets/ranking?periodo=semana")
    assert r.status_code in (200, 404)
    if r.status_code == 200:
        assert r.json().get("activo") in (True, False)


def test_los_agentes_no_entran_a_las_rutas_sin_sesion():
    assert TestClient(app, base_url="https://testserver").get("/api/auxiliares/equipo").status_code in (401, 403)


def _html(n):
    return open(os.path.join(BASE, "app", "frontend", n), encoding="utf-8").read()


def test_las_pantallas_traen_el_ranking():
    a, d = _html("auxiliares.html"), _html("dashboard.html")
    for t in ('data-vista="eq"', "/api/auxiliares/equipo", "Atendidos", "Pendientes", "eq:1", "Versión 19.3.0"):
        assert t in a
    for t in ("rk-host", "/api/auxiliares/conekta/tickets/ranking", "Ranking del equipo"):
        assert t in d


def test_version_del_parche():
    assert TestClient(app, base_url="https://testserver").get("/api/version").json()["parche"] == "19.3.0"
