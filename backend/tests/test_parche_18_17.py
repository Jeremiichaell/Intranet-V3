"""Parche 18.17: retros de asistencia (faltas y retardos) de Team Leaders y Supervisores, en Liderazgo y administración.
Las ve Dirección; solo Ramsés y Jeremy las preparan, quitan y restauran."""
import datetime as dt

from app.bitacora import retro_avisos, store
from app.notify import retros as nr
from test_retros_sin_base import cli, correos, sin_base  # noqa: F401  (fixtures y ayudante)

JER, RAM = "jeremy.resendiz@grupocsi.com", "ramses.sanchez@grupocsi.com"
FALTA = {"no_empleado": 84356, "fecha": "2026-11-03", "clave": "F|84356|2026-11-03", "tipo": "faltas", "nombre": "Ramses Prueba Lider", "texto": "falta", "campana": "lider"}
RETRO = {"tipo": "asistencia", "no_empleado": 84356, "fecha": "2026-11-05", "campana": "lider", "datos": {"clave": "F|84356|2026-11-03", "cubre": ["F|84356|2026-11-03"], "snap": {}}}


def _jer():
    return cli("Dirección", JER)


def _ram():
    return cli("Dirección", RAM)


def _otro():                                                   # otra persona con perfil Dirección (p. ej. de otra empresa del grupo)
    return cli("Dirección", "luis.luna@grupocsi.com")


def test_ramses_y_jeremy_guardan_y_nadie_mas(sin_base):  # noqa: F811
    assert _jer().post("/api/bitacora/retros", json=RETRO).status_code == 200
    assert _jer().post("/api/bitacora/retros", json=RETRO).status_code == 409                      # el mismo evento no se duplica
    assert _ram().post("/api/bitacora/retros", json=dict(RETRO, no_empleado=84357, datos={"clave": "F|84357|2026-11-03", "snap": {}})).status_code == 200
    assert _otro().post("/api/bitacora/retros", json=dict(RETRO, no_empleado=84358, datos={"clave": "F|84358|2026-11-03", "snap": {}})).status_code == 403
    assert cli("Supervisor", "sup@example.com").post("/api/bitacora/retros", json=RETRO).status_code == 403


def test_dirección_las_ve_pero_un_supervisor_no(sin_base):  # noqa: F811
    _jer().post("/api/bitacora/retros", json=RETRO)
    for c in (_jer(), _ram(), _otro()):
        r = c.get("/api/bitacora/retros", params={"tipo": "asistencia", "campana": "lider"})
        assert r.status_code == 200 and len(r.json()["retros"]) == 1
    assert cli("Supervisor", "sup@example.com").get("/api/bitacora/retros", params={"tipo": "asistencia", "campana": "lider"}).status_code == 403
    assert _jer().get("/api/bitacora/retros", params={"tipo": "asistencia"}).json()["retros"] == []   # no se mezcla con Conekta
    assert _jer().get("/api/bitacora/retros", params={"tipo": "calidad", "campana": "lider"}).status_code == 400


def test_quitar_restaurar_y_pendientes_solo_los_dos(sin_base):  # noqa: F811
    r = _ram().post("/api/bitacora/retros/descartar", json=FALTA)
    assert r.status_code == 200 and r.json()["aviso"] is False                                       # Dirección no manda aviso por quitar
    assert store.clave_resuelta(FALTA["clave"], "lider") and not store.clave_resuelta(FALTA["clave"])
    assert _otro().post("/api/bitacora/retros/descartar", json=dict(FALTA, clave="F|84356|2026-11-04", fecha="2026-11-04")).status_code == 403
    assert _otro().post(f"/api/bitacora/retros/{r.json()['id']}/restaurar").status_code == 403
    assert _otro().post("/api/bitacora/retros/pendientes", json={"completo": True, "items": [], "campana": "lider"}).status_code == 403
    assert _jer().post(f"/api/bitacora/retros/{r.json()['id']}/restaurar").status_code == 200
    assert not store.clave_resuelta(FALTA["clave"], "lider")


def test_no_se_puede_editar_una_retro_de_lideres_sin_ser_uno_de_los_dos(sin_base):  # noqa: F811
    rid = _jer().post("/api/bitacora/retros", json=RETRO).json()["id"]
    assert _otro().put(f"/api/bitacora/retros/{rid}", json={"datos": {"clave": "x"}}).status_code == 403
    assert _ram().put(f"/api/bitacora/retros/{rid}", json={"datos": {"clave": "F|84356|2026-11-03", "snap": {}}}).status_code == 200


def test_la_pagina_trae_las_retros_de_liderazgo_y_quien_puede_brindarlas(sin_base):  # noqa: F811
    from app.routers import bitacora as rb
    _jer().post("/api/bitacora/retros", json=RETRO)
    p = rb.retros_dict({"correo": JER, "nombre": "J", "perfil": "Dirección"})
    assert len(p["retros_camp"]["lider"]["asistencia"]) == 1 and p["yo"]["puede_retros_lider"] is True and p["retros"]["asistencia"] == []
    o = rb.retros_dict({"correo": "luis.luna@grupocsi.com", "nombre": "L", "perfil": "Dirección"})
    assert len(o["retros_camp"]["lider"]["asistencia"]) == 1 and o["yo"]["puede_retros_lider"] is False
    s = rb.retros_dict({"correo": "sup@example.com", "nombre": "S", "perfil": "Supervisor"})
    assert "lider" not in s["retros_camp"] and s["yo"]["puede_retros_lider"] is False


def test_la_lista_de_quienes_se_cambia_con_la_variable(sin_base, monkeypatch):  # noqa: F811
    monkeypatch.setenv("RETROS_LIDER_QUIENES", "luis.luna@grupocsi.com")
    assert _otro().post("/api/bitacora/retros", json=RETRO).status_code == 200
    assert _jer().post("/api/bitacora/retros/descartar", json=FALTA).status_code == 403


def test_el_aviso_de_48_horas_incluye_a_los_lideres_y_los_nombra(sin_base, correos):  # noqa: F811
    mx = retro_avisos.TZ
    item = dict(key="F|84356|2026-11-03", no_empleado=84356, nombre="Ramses Prueba Lider", tipo="faltas", fecha=dt.date(2026, 11, 3), texto="falta")
    assert _jer().post("/api/bitacora/retros/pendientes", json={"completo": True, "items": [dict(item, fecha="2026-11-03")], "campana": "lider"}).status_code == 200
    v = retro_avisos.vencidas_todas(dt.datetime(2026, 11, 6, 7, tzinfo=mx))
    assert [x["campana"] for x in v] == ["lider"]
    m = nr.build_resumen(v, dt.datetime(2026, 11, 6, 7, tzinfo=mx))
    assert "Liderazgo y administración" in m["text"] and "Ramses Prueba Lider" in m["text"]
