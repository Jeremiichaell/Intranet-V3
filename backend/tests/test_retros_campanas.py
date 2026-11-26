"""Retros de asistencia en las campañas dadas de alta desde el dashboard (Getnet…): se guardan, se quitan y se vigilan por campaña; Conekta sigue igual."""
import datetime as dt

import pytest

from app.bitacora import retro_avisos, store
from app.notify import retros as nr
from test_retros_sin_base import cli, correos, sin_base  # noqa: F401  (fixtures y ayudante)

CAMP = "getnet"
FALTA = {"no_empleado": 200003, "fecha": "2026-11-03", "clave": "F|200003|2026-11-03", "tipo": "faltas", "nombre": "Ana Lucía Soto", "texto": "falta"}
RETRO = {"tipo": "asistencia", "no_empleado": 200003, "fecha": "2026-11-05", "campana": CAMP, "datos": {"clave": "F|200003|2026-11-03", "cubre": ["F|200003|2026-11-03"], "snap": {}}}


@pytest.fixture()
def getnet(monkeypatch, sin_base):  # noqa: F811
    from app.asistencia import permisos
    from app.campanas import store as cstore
    monkeypatch.setattr(cstore, "definidas", lambda: {CAMP: {"nombre": "Getnet Onboarding"}})
    real = permisos.puede_modificar
    monkeypatch.setattr(permisos, "puede_modificar", lambda c, s: True if s.get("perfil") == "Dirección" else (c == CAMP and s.get("correo") == "sup.getnet@example.com"))
    yield
    monkeypatch.setattr(permisos, "puede_modificar", real)


def _dir():
    return cli("Dirección", "jeremy@example.com")


def test_la_retro_se_guarda_en_su_campana_y_no_se_mezcla_con_conekta(getnet):
    c = _dir()
    assert c.post("/api/bitacora/retros", json=RETRO).status_code == 200
    assert c.post("/api/bitacora/retros", json=RETRO).status_code == 409                 # el mismo evento no se duplica en la campaña
    assert len(c.get("/api/bitacora/retros", params={"tipo": "asistencia", "campana": CAMP}).json()["retros"]) == 1
    assert c.get("/api/bitacora/retros", params={"tipo": "asistencia"}).json()["retros"] == []         # Conekta no ve la de Getnet
    conekta = dict(RETRO, campana="")
    assert c.post("/api/bitacora/retros", json=conekta).status_code == 200               # la misma clave en Conekta es otro evento
    assert store.clave_resuelta("F|200003|2026-11-03", CAMP) and store.clave_resuelta("F|200003|2026-11-03")


def test_solo_direccion_y_los_supervisores_de_esa_campana(getnet):
    ajeno, suyo = cli("Supervisor", "otro@example.com"), cli("Supervisor", "sup.getnet@example.com")
    assert ajeno.post("/api/bitacora/retros", json=RETRO).status_code == 403
    assert ajeno.get("/api/bitacora/retros", params={"tipo": "asistencia", "campana": CAMP}).status_code == 403
    assert ajeno.post("/api/bitacora/retros/descartar", json=dict(FALTA, campana=CAMP)).status_code == 403
    assert ajeno.post("/api/bitacora/retros/pendientes", json={"completo": True, "items": [], "campana": CAMP}).status_code == 403
    assert suyo.post("/api/bitacora/retros", json=RETRO).status_code == 200
    assert ajeno.post("/api/bitacora/retros", json=dict(RETRO, campana="")).status_code == 200        # Conekta sigue como siempre para cualquier Supervisor


def test_campana_inexistente_y_calidad_solo_en_conekta(getnet):
    c = _dir()
    assert c.post("/api/bitacora/retros", json=dict(RETRO, campana="no-existe")).status_code == 404
    assert c.post("/api/bitacora/retros", json=dict(RETRO, tipo="calidad")).status_code == 400
    assert c.get("/api/bitacora/retros", params={"tipo": "calidad", "campana": CAMP}).status_code == 400


def test_quitar_y_restaurar_en_la_campana(getnet, correos):  # noqa: F811
    sup = cli("Supervisor", "sup.getnet@example.com")
    r = sup.post("/api/bitacora/retros/descartar", json=dict(FALTA, campana=CAMP))
    assert r.status_code == 200 and r.json()["aviso"] is True
    assert store.clave_resuelta(FALTA["clave"], CAMP) and not store.clave_resuelta(FALTA["clave"])      # solo en Getnet
    assert "Getnet Onboarding" in correos[0]                                                           # el correo dice de qué campaña es
    assert sup.post("/api/bitacora/retros/descartar", json=dict(FALTA, campana=CAMP)).status_code == 409
    assert _dir().post(f"/api/bitacora/retros/{r.json()['id']}/restaurar").status_code == 200
    assert not store.clave_resuelta(FALTA["clave"], CAMP)


def test_los_pendientes_de_cada_campana_se_cierran_por_separado(getnet):
    mx = retro_avisos.TZ
    ahora = dt.datetime(2026, 11, 4, 9, tzinfo=mx)
    item = dict(key="F|200003|2026-11-03", no_empleado=200003, nombre="Ana Lucía Soto", tipo="faltas", fecha=dt.date(2026, 11, 3), texto="falta")
    retro_avisos.reportar([item], True, ahora=ahora, campana=CAMP)
    retro_avisos.reportar([dict(item, key="F|88624|2026-11-03", no_empleado=88624, nombre="Jose Alberto")], True, ahora=ahora)
    retro_avisos.reportar([], True, ahora=ahora)                                                        # la cuadrícula de Conekta ya no trae nada: solo cierra lo de Conekta
    vence = dt.datetime(2026, 11, 6, 7, tzinfo=mx)
    v = retro_avisos.vencidas_todas(vence)
    assert [x["campana"] for x in v] == [CAMP]


def test_un_solo_correo_diario_con_las_retros_de_todas_las_campanas(getnet, correos):  # noqa: F811
    mx = retro_avisos.TZ
    ahora = dt.datetime(2026, 11, 4, 9, tzinfo=mx)
    base = dict(tipo="faltas", fecha=dt.date(2026, 11, 3), texto="falta")
    retro_avisos.reportar([dict(base, key="F|88624|2026-11-03", no_empleado=88624, nombre="Jose Alberto Flores")], True, ahora=ahora)
    retro_avisos.reportar([dict(base, key="F|200003|2026-11-03", no_empleado=200003, nombre="Ana Lucía Soto")], True, ahora=ahora, campana=CAMP)
    assert retro_avisos.revisar(dt.datetime(2026, 11, 6, 7, tzinfo=mx), enviar=nr.notificar_resumen) == 2
    assert len(correos) == 1 and "2 retros de asistencia pendientes" in correos[0]
    assert retro_avisos.revisar(dt.datetime(2026, 11, 6, 15, tzinfo=mx), enviar=nr.notificar_resumen) == 0      # y no sale otro ese día


def test_el_correo_etiqueta_la_campana_nueva_y_no_cambia_el_de_conekta(getnet):
    ahora = dt.datetime(2026, 11, 6, 7, tzinfo=retro_avisos.TZ)
    ana = {"nombre": "Ana Lucía Soto", "tipo": "faltas", "fecha": "2026-11-03", "texto": "falta", "campana": CAMP}
    jose = {"nombre": "Jose Alberto", "tipo": "faltas", "fecha": "2026-11-03", "texto": "falta"}
    m = nr.build_resumen([ana, jose], ahora)
    assert "Ana Lucía Soto" in m["text"] and "Getnet Onboarding" in m["text"]
    assert m["text"].count("Getnet Onboarding") == 1                                                  # solo la fila de la campaña nueva lleva etiqueta


def test_la_pagina_trae_las_retros_de_las_campanas_que_el_usuario_puede_ver(getnet):
    from app.routers import bitacora as rb
    _dir().post("/api/bitacora/retros", json=RETRO)
    p = rb.retros_dict({"correo": "jeremy@example.com", "nombre": "J", "perfil": "Dirección"})
    assert len(p["retros_camp"][CAMP]["asistencia"]) == 1 and p["retros"]["asistencia"] == []
    q = rb.retros_dict({"correo": "otro@example.com", "nombre": "O", "perfil": "Supervisor"})
    assert q["retros_camp"] == {}                                                                      # un supervisor ajeno no las recibe
