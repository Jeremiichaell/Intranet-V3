"""Parche 19.0.6 · modo operativo de supervisores: conexión, actividades con inicio y fin, permisos y el interruptor del dash."""
import datetime as dt
import os

import pytest
from fastapi.testclient import TestClient

from app.auxiliares import store as ax
from app.main import app
from app.operativo import store
from tests.test_asistencia import session_cookie

SUP = "janet.lara@grupocsi.com"
OTRA = "rodrigo.contreras@grupocsi.com"


def cl(correo=SUP, perfil="Supervisor"):
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie(correo=correo, perfil=perfil))
    return c


@pytest.fixture(autouse=True)
def reloj(tmp_path, monkeypatch):
    monkeypatch.setenv("ASISTENCIA_DATA_DIR", str(tmp_path))
    t = {"v": dt.datetime(2026, 12, 8, 15, 30)}                    # 09:30 en Ciudad de México
    monkeypatch.setattr(ax, "ahora", lambda: t["v"])
    return t


def act(**o):
    d = {"tipo": "Factura", "ref": "DF-0020053", "ini": "09:00", "fin": "09:30", "comentario": "Revisé la factura y la mandé al cliente"}
    d.update(o)
    return d


def test_conectar_registrar_y_salir(reloj):
    c = cl()
    j = c.get("/api/operativo/estado").json()
    assert j["conectado"] is False and j["fecha"] == "2026-12-08" and j["tipos"][0] == "Factura"
    j = c.post("/api/operativo/conectar").json()
    assert j["conectado"] and j["desde"] == "09:30"
    reloj["v"] = dt.datetime(2026, 12, 8, 17, 0)                   # 11:00
    assert c.post("/api/operativo/conectar").json()["sesiones"] == [{"a": "09:30", "b": None}]      # ya conectado: no abre otra
    j = c.post("/api/operativo/actividad", json=act(ini="09:30", fin="10:15")).json()
    assert j["min_actividades"] == 45 and j["actividades"][0]["ref"] == "DF-0020053" and j["min_conectado"] == 90
    j = c.post("/api/operativo/salir").json()
    assert j["conectado"] is False and j["sesiones"] == [{"a": "09:30", "b": "11:00"}] and j["min_conectado"] == 90


def test_la_actividad_pide_comentario_horas_validas_y_no_empieza_en_el_futuro():
    c = cl()
    assert c.post("/api/operativo/actividad", json=act(comentario="  ")).status_code == 422
    assert c.post("/api/operativo/actividad", json=act(ini="10:00", fin="09:30")).status_code == 422
    assert c.post("/api/operativo/actividad", json=act(ini="9:0")).status_code == 422
    assert c.post("/api/operativo/actividad", json=act(tipo="Cualquiera")).status_code == 422
    assert c.post("/api/operativo/actividad", json=act(ini="12:00", fin="13:00")).status_code == 422   # son las 09:30
    assert c.get("/api/operativo/estado").json()["actividades"] == []


def test_quitar_una_actividad():
    c = cl()
    i = c.post("/api/operativo/actividad", json=act()).json()["actividades"][0]["id"]
    assert c.delete("/api/operativo/actividad/" + i).json()["actividades"] == []
    assert c.delete("/api/operativo/actividad/" + i).status_code == 404


def test_cada_quien_ve_solo_lo_suyo_y_solo_supervisores_entran():
    cl().post("/api/operativo/actividad", json=act())
    assert cl(OTRA).get("/api/operativo/estado").json()["actividades"] == []
    assert cl(perfil="Dirección", correo="jeremy.resendiz@grupocsi.com").get("/api/operativo/estado").status_code == 200
    assert cl(perfil="Agente").get("/api/operativo/estado").status_code == 403
    sin = TestClient(app, base_url="https://testserver")
    assert sin.get("/api/operativo/estado").status_code == 401
    assert sin.get("/operativo", follow_redirects=False).status_code in (302, 307)


def test_la_pantalla_lleva_el_diseno_del_agente_y_el_dash_trae_el_interruptor():
    r = cl().get("/operativo")
    assert r.status_code == 200 and "/*__AUX_CSS__*/" not in r.text and ".ring" in r.text and "Registrar actividad" in r.text
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    html = open(os.path.join(base, "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert 'id="opSw"' in html and 'href="/operativo"' in html and "Modo operativo" in html
    assert store.a_min("09:30") == 570
