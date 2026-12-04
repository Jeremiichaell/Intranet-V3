"""Parche 19.0.5: una guardia en casa programada cuenta como Home office programado, y el supervisor pide la corrección de SUS incidencias."""
import datetime as dt

from tests.test_campanas import base  # noqa: F401
from tests.test_guardia import entorno  # noqa: F401
from tests.test_parche_18_28 import NOMBRE, NUM, activa, agente_http, client, regla, reloj  # noqa: F401


def _guardia(cod, fecha):
    """Marca la guardia directo en el dataset (el reloj de las pruebas cae en martes y la API solo la acepta en fin de semana)."""
    import json
    from app.asistencia import store as astore
    astore.apply_incidencia("conekta", "sup@example.com", [NOMBRE], fecha, fecha, "D", {})
    ds = astore.load("conekta")
    ag = [a for a in ds["agents"] if a["name"] == NOMBRE][0]
    ag["days"][fecha] = cod
    astore._atomic_write(astore._path("conekta", "json"), json.dumps(ds, ensure_ascii=False))


def test_guardia_en_casa_programada_deja_entrar_en_home(regla, reloj):
    activa(); c = agente_http()
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home"}).status_code == 409                       # sin Home ni guardia: sigue el candado
    _guardia("G", "2026-11-03")
    y = c.get("/api/auxiliares/yo").json()
    assert y["home_prog"]["hoy"] is True
    r = c.post("/api/auxiliares/iniciar", json={"modo": "home"})
    assert r.status_code == 200 and r.json()["mod"] == "home"


def test_guardia_presencial_no_cuenta_como_home(regla, reloj):
    activa(); c = agente_http()
    _guardia("GP", "2026-11-03")
    assert c.get("/api/auxiliares/yo").json()["home_prog"]["hoy"] is False
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home"}).status_code == 409


def test_guardia_de_otro_dia_aparece_en_proximos(regla, reloj):
    activa(); c = agente_http()
    _guardia("G", "2026-11-07")
    hp = c.get("/api/auxiliares/yo").json()["home_prog"]
    assert hp["hoy"] is False and hp["proximos"] == ["2026-11-07"]


def test_supervisor_pide_correccion_y_direccion_la_resuelve(base):
    from app.asistencia import correcciones, store as astore
    from tests import test_campanas as tcam
    tcam.crear()                                                           # Daniel Rivera (supervisor) y Laura Salas (TL) entran a Liderazgo
    daniel = tcam.cl("daniel.rivera@grupocsi.com", "Supervisor")
    hoy = correcciones.hoy_local()
    d = (hoy - dt.timedelta(days=2)).isoformat()
    assert daniel.post("/api/supervisor/correcciones", json={"fecha": d, "pedido": "AM", "motivo": "x"}).status_code == 400
    r = daniel.post("/api/supervisor/correcciones", json={"fecha": d, "pedido": "AM", "motivo": "sí llegué a tiempo, falló el checador"})
    assert r.status_code == 200, r.text
    assert r.json()["items"][0]["estado"] == "pendiente"
    assert daniel.post("/api/supervisor/correcciones", json={"fecha": d, "pedido": "AM", "motivo": "otra vez lo mismo"}).status_code == 400
    # otro supervisor, o un agente, no pide por él
    otro = tcam.cl("otro.sup@example.com", "Supervisor")
    assert otro.post("/api/supervisor/correcciones", json={"fecha": d, "pedido": "AM", "motivo": "sí llegué a tiempo"}).status_code == 403
    # el supervisor no se la aprueba a sí mismo; Dirección la ve y la resuelve
    cid = r.json()["items"][0]["id"]
    assert daniel.post(f"/api/correcciones/lider/{cid}/resolver", json={}).status_code == 403
    dire = tcam.cl()
    av = dire.get("/api/vacaciones/avisos").json()
    lid = [x for x in av["campanas"] if x["campana"] == "lider"][0]
    assert lid["nombre"] == "Liderazgo y administración" and lid["correcciones"]["pendientes"][0]["id"] == cid
    assert dire.post(f"/api/correcciones/lider/{cid}/resolver", json={}).status_code == 200
    ag = [a for a in astore.load("lider")["agents"] if "Daniel" in a["name"]][0]
    assert ag["days"][d] == "AM"
    est = {x["id"]: x for x in daniel.get("/api/supervisor/correcciones").json()["items"]}
    assert est[cid]["estado"] == "aprobada"


def test_los_tickets_son_los_de_la_bitacora_y_la_capa_se_puede_regresar(monkeypatch):
    from app.bitacora import overlay, store
    monkeypatch.setattr(overlay.db, "activo", lambda: True)
    fila = {"clave": "1", "datos": {"folio": "1", "est": "Resuelto"}}
    monkeypatch.setattr(store, "vigentes_por_clave", lambda m, *a, **k: {"1": fila} if m == "tickets" else {})
    monkeypatch.delenv("BITACORA_TICKETS_DE_LA_BITACORA", raising=False)
    assert overlay.capa()["tickets"] == {}                                  # por omisión: lo cargado al dash ya no pisa a la bitácora
    monkeypatch.setenv("BITACORA_TICKETS_DE_LA_BITACORA", "0")
    assert overlay.capa()["tickets"] == {"1": fila["datos"]}                # =0 regresa la capa tal como estaba


def test_cargar_tickets_al_dash_se_rechaza_salvo_que_se_regrese_la_capa(monkeypatch):
    from fastapi import HTTPException
    from app.routers import bitacora as rb
    import pytest
    c = type("C", (), {"modulo": "tickets", "filas": []})()
    monkeypatch.delenv("BITACORA_TICKETS_DE_LA_BITACORA", raising=False)
    with pytest.raises(HTTPException) as e:
        rb._validar(c, None)
    assert e.value.status_code == 410
