"""Edición de personal (parche 18.11): lápiz en Equipo de campañas y de Liderazgo. Nombre, No. de empleado, correo y horario con «vigente desde»."""
import datetime as dt

from app.campanas import edicion, store as cs
from tests.test_campanas import FILAS, base, cl, crear, JEREMY, RAMSES  # noqa: F401
from tests.test_guardia import entorno  # noqa: F401  (fixture autouse)


def personal(c, slug="getnetonboarding"):
    return {p["emp"]: p for p in c.get(f"/api/campanas/{slug}/personal").json()["personal"]}


def test_editar_nombre_y_horario_sin_dar_de_baja(base):
    c = cl(); assert crear(c).status_code == 200
    r = c.post("/api/campanas/getnetonboarding/editar", json={"emp": "200003", "nom": "Ana Lucía María", "ent": "07:00", "sal": "16:00", "ci": "11:00", "cf": "12:00", "desde": "2026-11-04"})
    assert r.status_code == 200, r.text
    p = personal(c)["200003"]
    assert p["dn"] == "Ana Lucía María Soto" and (p["ent"], p["sal"], p["ci"], p["cf"]) == ("07:00", "16:00", "11:00", "12:00")
    assert p["hh"] == [{"desde": "", "ent": "09:00", "sal": "18:00", "ci": "14:00", "cf": "15:00"}, {"desde": "2026-11-04", "ent": "07:00", "sal": "16:00", "ci": "11:00", "cf": "12:00"}]
    assert set(r.json()["cambio"]) >= {"nom", "dn", "horario"}
    assert len(personal(c)) == 4                                                  # nadie sobra ni falta


def test_el_horario_anterior_conserva_su_horario_en_la_historia(base):
    c = cl(); crear(c)
    c.post("/api/campanas/getnetonboarding/editar", json={"emp": "200003", "ent": "07:00", "sal": "16:00", "ci": "11:00", "cf": "12:00", "desde": "2026-11-04"})
    p = personal(c)["200003"]
    assert edicion.horario_en(p, "2026-11-03")["ent"] == "09:00"
    assert edicion.horario_en(p, "2026-11-04")["ent"] == "07:00"
    assert edicion.horario_en(p, "2026-12-01")["ent"] == "07:00"
    c.post("/api/campanas/getnetonboarding/editar", json={"emp": "200003", "ent": "08:00", "sal": "17:00", "ci": "12:00", "cf": "13:00", "desde": "2026-11-10"})
    p = personal(c)["200003"]
    assert [x["desde"] for x in p["hh"]] == ["", "2026-11-04", "2026-11-10"] and p["ent"] == "08:00"
    assert edicion.horario_en(p, "2026-11-09")["ent"] == "07:00"


def test_cambiar_el_numero_mueve_a_la_persona_y_libera_el_anterior(base):
    c = cl(); crear(c)
    r = c.post("/api/campanas/getnetonboarding/editar", json={"emp": "200003", "nuevo_emp": "200099"})
    assert r.status_code == 200, r.text
    ps = personal(c)
    assert "200003" not in ps and ps["200099"]["dn"] == "Ana Lucía Soto" and len(ps) == 4
    assert cs.campana_de("200099") == "getnetonboarding" and cs.campana_de("200003") is None
    # el número nuevo no puede ser de otra persona
    assert c.post("/api/campanas/getnetonboarding/editar", json={"emp": "200099", "nuevo_emp": "200004"}).status_code == 409
    assert c.post("/api/campanas/getnetonboarding/editar", json={"emp": "200099", "nuevo_emp": "12"}).status_code == 409


def test_no_se_puede_tomar_el_numero_de_otra_campana_ni_de_conekta(base, monkeypatch):
    c = cl(); crear(c)
    from app.routers import campanas as rc
    monkeypatch.setattr(rc, "_conekta", lambda: {"90001": "Gómez Ruiz Luis"})
    r = c.post("/api/campanas/getnetonboarding/editar", json={"emp": "200003", "nuevo_emp": "90001"})
    assert r.status_code == 409 and "Conekta" in r.json()["detail"]


def test_validaciones_de_la_edicion(base):
    c = cl(); crear(c)
    url = "/api/campanas/getnetonboarding/editar"
    assert c.post(url, json={"emp": "200003"}).status_code == 409                          # no cambió nada
    assert c.post(url, json={"emp": "200003", "ent": "25:00"}).status_code == 409
    assert c.post(url, json={"emp": "200003", "ent": "10:00", "sal": "09:00"}).status_code == 409
    assert c.post(url, json={"emp": "200003", "nom": ""}).status_code == 409
    assert c.post(url, json={"emp": "200003", "ent": "08:00", "sal": "17:00", "ci": "14:00", "cf": "15:00", "desde": "mañana"}).status_code == 409
    assert c.post(url, json={"emp": "999999", "nom": "X"}).status_code == 404
    assert c.post("/api/campanas/noexiste/editar", json={"emp": "200003", "nom": "X"}).status_code == 404


def test_permisos_de_la_edicion(base):
    c = cl(); crear(c)
    otro = cl("sup@example.com", "Supervisor")
    assert otro.post("/api/campanas/getnetonboarding/editar", json={"emp": "200003", "nom": "Otra"}).status_code == 403
    assert cl(RAMSES).post("/api/campanas/getnetonboarding/editar", json={"emp": "200003", "nom": "Ana Lucía Ramsés"}).status_code == 200


def test_la_edicion_se_ve_en_el_historial_y_se_deshace(base):
    c = cl(); crear(c)
    r = c.post("/api/campanas/getnetonboarding/editar", json={"emp": "200003", "ent": "07:00", "sal": "16:00", "ci": "11:00", "cf": "12:00"})
    lid = r.json()["lote"]
    lotes = c.get("/api/bitacora/historial").json()["lotes"]
    l = next(x for x in lotes if x["id"] == lid)
    assert l["modulo"] == "personal" and l["archivo"] == "edición" and l["detalle"].startswith("Edición de Ana Lucía Soto")
    assert c.post(f"/api/bitacora/lotes/{lid}/deshacer").status_code == 200
    p = personal(c)["200003"]
    assert p["ent"] == "09:00" and "hh" not in p


def test_el_correo_propio_no_cuenta_como_repetido_y_el_ajeno_si(base):
    c = cl(); crear(c)
    url = "/api/campanas/getnetonboarding/editar"
    assert c.post(url, json={"emp": "200002", "nuevo_emp": "200012", "mail": "laura.salas@grupocsi.com"}).status_code == 200
    assert c.post(url, json={"emp": "200012", "mail": "daniel.rivera@grupocsi.com"}).status_code == 409
    assert personal(c)["200012"]["rol"] == "team_leader"


def test_liderazgo_edita_a_los_de_alta_manual(base):
    c = cl(); crear(c)
    alta = {"emp": "310001", "pat": "Ruiz", "mat": "Ramírez", "nom": "Mariana", "rol": "team_leader", "ing": "2026-10-01", "ent": "10:00", "sal": "19:00", "mail": "mariana.ruiz@grupocsi.com"}
    assert c.post("/api/campanas/lideres/alta", json=alta).status_code == 200
    r = c.post("/api/campanas/lideres/editar", json={"emp": "310001", "ent": "07:00", "sal": "16:00", "desde": "2026-11-05"})
    assert r.status_code == 200, r.text
    m = next(x for x in c.get("/api/campanas/lideres").json()["lideres"] if x["emp"] == "310001")
    assert (m["ent"], m["sal"]) == ("07:00", "16:00") and m["hh"][0]["ent"] == "10:00" and m["hh"][-1]["desde"] == "2026-11-05"
    # parche 18.16: los líderes que vienen de una campaña también se editan desde Liderazgo (se cambia la fila de su campaña)
    assert c.post("/api/campanas/lideres/editar", json={"emp": "200001", "ent": "08:00", "sal": "17:00"}).status_code == 200
    assert personal(c)["200001"]["ent"] == "08:00"
    assert c.post("/api/campanas/lideres/editar", json={"emp": "999999", "ent": "08:00", "sal": "17:00"}).status_code == 404
    assert cl("sup@example.com", "Supervisor").post("/api/campanas/lideres/editar", json={"emp": "310001", "nom": "Otra"}).status_code == 403
    # y el correo cambia sin chocar con el propio
    assert c.post("/api/campanas/lideres/editar", json={"emp": "310001", "nuevo_emp": "310002"}).status_code == 200
    assert [x["emp"] for x in c.get("/api/campanas/lideres").json()["lideres"] if x["rol"] == "team_leader" and x["emp"].startswith("3100")] == ["310002"]
