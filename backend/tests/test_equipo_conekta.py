"""Equipo de Conekta con el mismo panel que las campañas (parche 18.11): listar, editar horario, editar a quien se dio de alta en el dash, baja y reactivar."""
import datetime as dt
import json
import os

from app.auxiliares import roster
from app.bitacora import store as bstore
from app.campanas import conekta
from app.guardias import agentes
from app.routers import dashboard as dash_mod
from tests.test_campanas import base, cl, RAMSES  # noqa: F401
from tests.test_guardia import entorno  # noqa: F401  (fixture autouse)

ALTA = {"emp": "91000", "pat": "Lopez", "mat": "Ruiz", "nom": "Ana Maria", "pos": "Experts/SMB", "ing": "2026-10-05", "ent": "09:00", "sal": "18:00", "ci": None, "cf": None,
        "camp": "Conekta", "cn": "Lopez Ruiz Ana Maria", "dn": "Ana Maria Lopez Ruiz"}


def datos():
    ruta = os.environ["PERIOD_DATA_PATH"]
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump({"periods": {"2026-11": {"calidad": {"ranking": [{"nombre": "Gómez Ruiz Luis", "num": "44591"}]}, "produccion": {"agentes": [{"nombre": "Gómez Ruiz Luis", "num": "44591"}]}}},
                   "agentes_numeros": [{"num": "88514", "nombre": "Pérez López Ana María", "activo": True}, {"num": "44591", "nombre": "Gómez Ruiz Luis", "activo": True},
                                       {"num": "90001", "nombre": "Baja Persona Prueba", "activo": False}],
                   "agentes_horarios": [{"num": "88514", "nombre": "Pérez López Ana María", "entrada": "09:00", "salida": "18:00", "comida_ini": "14:00", "comida_fin": "15:00"},
                                        {"num": "44591", "nombre": "Gómez Ruiz Luis", "entrada": "10:00", "salida": "19:00", "comida_ini": None, "comida_fin": None}]}, f)


def alta():
    bstore.crear_lote("altas", "alta manual", "2026-11", "jeremy.resendiz@grupocsi.com", "Jeremy", [{"clave": "91000", "datos": dict(ALTA)}], {"cargadas": 1})
    conekta.invalidar()


def equipo(c):
    return {p["emp"]: p for p in c.get("/api/campanas/conekta/personal").json()["personal"]}


def test_lista_el_equipo_con_su_origen(base):
    datos(); alta()
    e = equipo(cl())
    assert e["88514"]["origen"] == "hoja" and (e["88514"]["ent"], e["88514"]["sal"], e["88514"]["ci"]) == ("09:00", "18:00", "14:00")
    assert e["91000"]["origen"] == "dash" and e["91000"]["dn"] == "Ana Maria Lopez Ruiz" and e["91000"]["pos"] == ["Experts/SMB"]
    assert e["90001"]["baja"]["hoja"] is True                                       # la baja que ya viene de la hoja Agentes
    assert "conexion" in e["88514"]


def test_editar_el_horario_de_quien_viene_de_la_hoja_llega_a_todos_lados(base):
    datos(); c = cl()
    r = c.post("/api/campanas/conekta/editar", json={"emp": "44591", "ent": "07:00", "sal": "16:00", "desde": "2026-11-09"})
    assert r.status_code == 200, r.text
    p = equipo(c)["44591"]
    assert (p["ent"], p["sal"]) == ("07:00", "16:00") and p["hh"][0] == {"desde": "", "ent": "10:00", "sal": "19:00", "ci": None, "cf": None}
    pl = roster.plantilla()["44591"]
    assert pl["tu"].startswith("07:00")                                              # Auxiliares y checador
    payload = dash_mod.get_period_payload_for_profile(dash_mod.Perfil.DIRECCION)                  # lo que ve el navegador
    h = next(x for x in payload["agentes_horarios"] if x["nombre"] == "Gómez Ruiz Luis")
    assert (h["entrada"], h["salida"]) == ("07:00", "16:00") and h["hist"][0]["entrada"] == "10:00" and h["hist"][-1]["desde"] == "2026-11-09"
    assert "num" not in h


def test_la_posicion_y_el_ingreso_de_la_hoja_se_cambian_en_la_bitacora(base):
    datos(); c = cl()
    for cuerpo in ({"emp": "44591", "pos": ["Tech Champs"]}, {"emp": "44591", "ing": "2026-01-01"}):
        r = c.post("/api/campanas/conekta/editar", json=cuerpo)
        assert r.status_code == 409 and "bitácora" in r.json()["detail"]


def test_editar_a_quien_se_dio_de_alta_en_el_dash_nombre_numero_y_horario(base):
    datos(); alta(); c = cl()
    r = c.post("/api/campanas/conekta/editar", json={"emp": "91000", "nuevo_emp": "91555", "nom": "Ana Maria Fernanda", "ent": "13:00", "sal": "22:00", "desde": "2026-11-10"})
    assert r.status_code == 200, r.text
    e = equipo(c)
    assert "91000" not in e and e["91555"]["dn"] == "Ana Maria Fernanda Lopez Ruiz"
    assert (e["91555"]["ent"], e["91555"]["sal"]) == ("13:00", "22:00") and e["91555"]["emp0"] == "91000"
    assert "91555" in agentes.vigentes() and "91000" not in agentes.vigentes()
    assert roster.plantilla()["91555"]["tu"].startswith("13:00")
    # una segunda edición parte de lo ya editado
    assert c.post("/api/campanas/conekta/editar", json={"emp": "91555", "pat": "Lopez Rios"}).status_code == 200
    e = equipo(c)["91555"]
    assert e["dn"] == "Ana Maria Fernanda Lopez Rios Ruiz" and e["ent"] == "13:00" and len(e["hh"]) == 2 and e["emp0"] == "91000"


def test_el_numero_nuevo_no_puede_ser_de_otra_persona(base):
    datos(); alta(); c = cl()
    for n in ("88514", "44591"):
        r = c.post("/api/campanas/conekta/editar", json={"emp": "91000", "nuevo_emp": n})
        assert r.status_code == 409 and "Conekta" in r.json()["detail"]
    assert c.post("/api/campanas/conekta/editar", json={"emp": "91000", "nuevo_emp": "12"}).status_code == 409


def test_baja_saca_a_la_persona_de_asistencia_y_auxiliares_y_se_reactiva(base):
    datos(); alta(); c = cl()
    assert "44591" in roster.plantilla()
    r = c.post("/api/campanas/conekta/baja", json={"emp": "44591", "fecha": dt.date.today().isoformat(), "motivo": "Renuncia voluntaria"})
    assert r.status_code == 200, r.text
    assert "44591" not in roster.plantilla()
    p = equipo(c)["44591"]
    assert p["baja"]["motivo"] == "Renuncia voluntaria"
    payload = dash_mod.get_period_payload_for_profile(dash_mod.Perfil.DIRECCION)
    assert all(h["nombre"] != "Gómez Ruiz Luis" for h in payload["agentes_horarios"])
    prod = payload["periods"]["2026-11"]["produccion"]["agentes"][0]
    assert prod["baja_desde"] == dt.date.today().isoformat()
    assert c.post("/api/campanas/conekta/editar", json={"emp": "44591", "ent": "08:00", "sal": "17:00"}).status_code == 409            # primero se reactiva
    assert c.post("/api/campanas/conekta/reactivar", json={"emp": "44591"}).status_code == 200
    assert "44591" in roster.plantilla() and "baja" not in equipo(c)["44591"]
    # la baja de quien se dio de alta en el dash
    assert c.post("/api/campanas/conekta/baja", json={"emp": "91000", "fecha": dt.date.today().isoformat(), "motivo": "Abandono de empleo"}).status_code == 200
    assert "91000" not in roster.plantilla() and "91000" not in agentes.vigentes()
    # una baja que viene de la hoja no se reactiva desde aquí
    assert c.post("/api/campanas/conekta/reactivar", json={"emp": "90001"}).status_code == 404


def test_baja_con_fecha_futura_rige_hasta_ese_dia(base):
    datos(); c = cl()
    futuro = (dt.date.today() + dt.timedelta(days=5)).isoformat()
    assert c.post("/api/campanas/conekta/baja", json={"emp": "44591", "fecha": futuro, "motivo": "Término de contrato"}).status_code == 200
    assert "44591" in roster.plantilla() and equipo(c)["44591"]["baja"]["futura"] is True


def test_permisos_y_validaciones(base):
    datos(); sup = cl("sup@example.com", "Supervisor")
    assert sup.get("/api/campanas/conekta/personal").status_code == 200
    assert sup.post("/api/campanas/conekta/editar", json={"emp": "44591", "ent": "08:00", "sal": "17:00"}).status_code == 403
    assert sup.post("/api/campanas/conekta/baja", json={"emp": "44591", "fecha": "2026-11-10", "motivo": "x"}).status_code == 403
    c = cl()
    assert c.post("/api/campanas/conekta/editar", json={"emp": "44591"}).status_code == 409                  # no cambió nada
    assert c.post("/api/campanas/conekta/editar", json={"emp": "44591", "ent": "25:00", "sal": "17:00"}).status_code == 409
    assert c.post("/api/campanas/conekta/editar", json={"emp": "00000", "ent": "08:00", "sal": "17:00"}).status_code == 404
    assert c.post("/api/campanas/conekta/baja", json={"emp": "44591", "fecha": "", "motivo": ""}).status_code == 409
    assert cl(RAMSES).post("/api/campanas/conekta/editar", json={"emp": "44591", "ent": "08:00", "sal": "17:00"}).status_code == 200


def test_las_ediciones_se_ven_en_el_historial_y_se_deshacen(base):
    datos(); c = cl()
    lid = c.post("/api/campanas/conekta/editar", json={"emp": "44591", "ent": "07:00", "sal": "16:00"}).json()["lote"]
    l = next(x for x in c.get("/api/bitacora/historial").json()["lotes"] if x["id"] == lid)
    assert l["modulo"] == "cedit" and l["detalle"].startswith("Edición de Gómez Ruiz Luis")
    assert c.post(f"/api/bitacora/lotes/{lid}/deshacer").status_code == 200
    assert equipo(c)["44591"]["ent"] == "10:00" and roster.plantilla()["44591"]["tu"].startswith("10:00")


def test_sin_capa_period_data_queda_como_estaba(base):
    datos()
    assert dash_mod.get_period_payload_for_profile(dash_mod.Perfil.DIRECCION)["agentes_horarios"][0]["entrada"] == "09:00"
