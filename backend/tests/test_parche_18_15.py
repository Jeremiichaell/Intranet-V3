"""Parche 18.15: reingreso en Conekta (la alta nueva reemplaza la baja), eliminar campañas sin restricciones y el nombre de la campaña en los avisos."""
import json
import os

from app.bitacora import overlay, store as bstore
from app.campanas import conekta
from app.notify import asistencia as nasist
from tests.test_campanas import base, cl, crear  # noqa: F401
from tests.test_equipo_conekta import datos, equipo
from tests.test_guardia import entorno  # noqa: F401  (fixture autouse)

NUEVA = {"emp": "88514", "pat": "Perez", "mat": "Lopez", "nom": "Ana Maria", "pos": "Experts/SMB", "ing": "2026-11-10", "ent": "11:00", "sal": "20:00", "ci": "15:00", "cf": "16:00",
         "camp": "Conekta", "cn": "Perez Lopez Ana Maria", "dn": "Ana Maria Perez Lopez"}


def _alta_nueva(datos_=None):
    bstore.crear_lote("altas", "alta manual", "2026-11", "jeremy.resendiz@grupocsi.com", "Jeremy", [{"clave": "88514", "datos": dict(datos_ or NUEVA)}], {"cargadas": 1})
    conekta.invalidar()


def test_dar_de_baja_y_volver_a_dar_de_alta_conserva_numero_y_horario(base):
    datos(); c = cl()
    assert c.post("/api/campanas/conekta/baja", json={"emp": "88514", "fecha": "2026-11-01", "motivo": "Otro"}).status_code == 200
    assert equipo(c)["88514"]["baja"]                                                              # quedó de baja
    assert "88514" in conekta.bajas_vigentes()                                                     # y el cuadro de altas la deja capturar de nuevo
    _alta_nueva()
    p = equipo(c)["88514"]
    assert "baja" not in p                                                                         # ya no está en Bajas
    assert (p["ent"], p["sal"], p["ci"], p["cf"]) == ("11:00", "20:00", "15:00", "16:00") and p["origen"] == "dash" and p["emp"] == "88514"
    assert "88514" not in conekta.bajas_vigentes()
    data = conekta.cargar_json()                                                                   # lo que leen Asistencia, Auxiliares y el checador
    h = next(x for x in data["agentes_horarios"] if x["num"] == "88514")
    assert (h["entrada"], h["salida"], h["comida_ini"]) == ("11:00", "20:00", "15:00") and h["nombre"] == "Perez Lopez Ana Maria"
    a = next(x for x in data["agentes_numeros"] if x["num"] == "88514")
    assert a["activo"] is True


def test_la_alta_nueva_le_gana_a_una_edicion_vieja(base):
    datos(); c = cl()
    assert c.post("/api/campanas/conekta/editar", json={"emp": "88514", "ent": "07:00", "sal": "16:00", "desde": "2026-11-02"}).status_code == 200
    assert c.post("/api/campanas/conekta/baja", json={"emp": "88514", "fecha": "2026-11-03", "motivo": "Otro"}).status_code == 200
    _alta_nueva()
    p = equipo(c)["88514"]
    assert (p["ent"], p["sal"]) == ("11:00", "20:00") and "baja" not in p                          # no vuelve el 07:00 de la edición anterior


def test_una_edicion_posterior_a_la_alta_si_se_respeta(base):
    datos(); c = cl()
    assert c.post("/api/campanas/conekta/baja", json={"emp": "88514", "fecha": "2026-11-01", "motivo": "Otro"}).status_code == 200
    _alta_nueva()
    assert c.post("/api/campanas/conekta/editar", json={"emp": "88514", "ent": "12:00", "sal": "21:00", "desde": "2026-11-12"}).status_code == 200
    assert (equipo(c)["88514"]["ent"], equipo(c)["88514"]["sal"]) == ("12:00", "21:00")


def test_la_validacion_de_altas_deja_repetir_solo_a_quien_esta_de_baja(base):
    datos(); c = cl()
    fila = {"emp": "88514", "pat": "Perez", "mat": "Lopez", "nom": "Ana Maria", "pos": "Experts/SMB", "ing": "2026-11-10", "ent": "11:00", "sal": "20:00", "ci": "", "cf": "", "camp": ""}
    from app.bitacora import validar
    ctx = validar.Contexto(__import__("datetime").date(2026, 11, 16), {"88514": {"n": "Ana", "t": "Experts/SMB", "baja": None}}, {}, [])
    r = validar.validar_altas([dict(fila)], ctx)[0]
    assert any("ya existe" in e for e in r["er"])                                                  # sin baja: sigue bloqueado
    ctx.reingresables = {"88514"}
    r = validar.validar_altas([dict(fila)], ctx)[0]
    assert not r["er"] and any("dado de baja" in a for a in r["av"])                               # de baja: se permite, con aviso


def test_eliminar_una_campana_con_movimientos_y_volver_a_crearla(base, monkeypatch):
    assert crear(cl()).status_code == 200
    from app.campanas import store as cs
    monkeypatch.setattr(cs, "uso", lambda slug: "ya tiene movimientos de Auxiliares")             # antes esto bloqueaba con 409
    c = cl()
    slug = list(cs.definidas())[0]
    r = c.post(f"/api/campanas/{slug}/deshacer")
    assert r.status_code == 200, r.text
    assert r.json()["conserva"] == "ya tiene movimientos de Auxiliares" and slug not in cs.definidas()
    assert crear(cl()).status_code == 200                                                          # se vuelve a crear con el mismo nombre
    assert slug in cs.definidas()


def test_el_aviso_por_correo_trae_el_nombre_de_la_campana(base):
    assert crear(cl()).status_code == 200
    from app.campanas import store as cs
    slug = list(cs.definidas())[0]
    assert nasist._camp_nombre(slug) == cs.definidas()[slug]["nombre"]
    assert nasist._camp_nombre("conekta") == "Conekta"
    assert nasist._camp_nombre("campana-rara") == "Campana-rara"
