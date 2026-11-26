"""Parche 18.16: en «Liderazgo y administración» todos tienen baja y lápiz (no solo la alta manual) y se les puede asignar o quitar una campaña."""
import datetime as dt
import json

from app.campanas import store as cs
from tests.test_campanas import ADMIN, MARIANA, base, cl, crear, _lids  # noqa: F401
from tests.test_guardia import entorno  # noqa: F401  (fixture autouse)

HOY = dt.date.today().isoformat()


def conekta_con_rodrigo(monkeypatch, tmp_path):
    p = tmp_path / "period_data.json"
    p.write_text(json.dumps({"agentes_numeros": [
        {"num": "88514", "nombre": "Rodrigo Israel Contreras Bazán", "activo": True},
        {"num": "44591", "nombre": "Alejandro Muñoz Zuñiga", "activo": True}],
        "agentes_horarios": [{"nombre": "Rodrigo Israel Contreras Bazán", "entrada": "09:00", "salida": "18:00"}]}), encoding="utf-8")
    monkeypatch.setenv("PERIOD_DATA_PATH", str(p))


def baja(c, emp, **kw):
    return c.post("/api/campanas/lideres/baja", json=dict({"emp": emp, "fecha": HOY, "motivo": "Renuncia voluntaria"}, **kw))


def test_baja_y_reactivar_del_lider_que_llego_por_layout(base):
    assert crear().status_code == 200                                              # Daniel (Supervisor) y Laura (Team Leader) vienen del layout de Getnet
    c = cl()
    ls = {x["emp"]: x for x in _lids(c)["lideres"]}
    assert ls["200002"]["origen"] == "campana"
    r = baja(c, "200002")
    assert r.status_code == 200, r.text
    j = _lids(c)
    assert "200002" not in {x["emp"] for x in j["lideres"]} and [x["emp"] for x in j["bajas"]] == ["200002"]
    assert j["bajas"][0]["baja"]["motivo"] == "Renuncia voluntaria"
    eq = {p["emp"]: p for p in c.get("/api/campanas/getnetonboarding/personal").json()["personal"]}
    assert eq["200002"]["baja"]["motivo"] == "Renuncia voluntaria"                  # también se ve en el Equipo de la campaña
    assert c.post("/api/campanas/lideres/reactivar", json={"emp": "200002"}).status_code == 200
    j = _lids(c)
    assert "200002" in {x["emp"] for x in j["lideres"]} and j["bajas"] == []


def test_baja_solo_de_una_campana_y_regla_de_responsable(base):
    assert crear().status_code == 200
    c = cl()
    assert baja(c, "200001", campana="otra").status_code == 409                    # no está en esa campaña
    assert baja(c, "200001", fecha="").status_code == 409
    assert baja(c, "200001", campana="getnetonboarding").status_code == 200        # queda el agente: la campaña no se queda sin responsable
    assert "200001" in {x["emp"] for x in _lids(c)["bajas"]}
    assert cl("sup@example.com", "Supervisor").post("/api/campanas/lideres/baja", json={"emp": "200002", "fecha": HOY, "motivo": "x"}).status_code == 403


def test_baja_del_supervisor_de_conekta(base, monkeypatch, tmp_path):
    conekta_con_rodrigo(monkeypatch, tmp_path)
    c = cl()
    assert "88514" in {x["emp"] for x in _lids(c)["lideres"]}
    r = baja(c, "88514")
    assert r.status_code == 200, r.text
    j = _lids(c)
    assert "88514" not in {x["emp"] for x in j["lideres"]} and "88514" in {x["emp"] for x in j["bajas"]}
    assert c.post("/api/campanas/lideres/reactivar", json={"emp": "88514"}).status_code == 200
    j = _lids(c)
    assert "88514" in {x["emp"] for x in j["lideres"]} and j["bajas"] == []


def test_lapiz_del_lider_de_layout_cambia_la_fila_de_su_campana(base):
    assert crear().status_code == 200
    c = cl()
    r = c.post("/api/campanas/lideres/editar", json={"emp": "200002", "mail": "laura.nueva@grupocsi.com", "ent": "08:00", "sal": "17:00", "desde": "2026-11-02"})
    assert r.status_code == 200, r.text
    eq = {p["emp"]: p for p in c.get("/api/campanas/getnetonboarding/personal").json()["personal"]}
    assert eq["200002"]["mail"] == "laura.nueva@grupocsi.com" and (eq["200002"]["ent"], eq["200002"]["sal"]) == ("08:00", "17:00")
    assert {x["emp"]: x for x in _lids(c)["lideres"]}["200002"]["mail"] == "laura.nueva@grupocsi.com"


def test_lapiz_del_supervisor_de_conekta_y_su_baja_completa(base, monkeypatch, tmp_path):
    conekta_con_rodrigo(monkeypatch, tmp_path)
    c = cl()
    assert c.post("/api/campanas/lideres/editar", json={"emp": "88514", "nuevo_emp": "88599", "ing": "2024-03-04", "mail": "rodrigo.c@grupocsi.com"}).status_code == 409   # el número de la hoja se cambia en la hoja
    r = c.post("/api/campanas/lideres/editar", json={"emp": "88514", "ing": "2024-03-04", "mail": "rodrigo.c@grupocsi.com"})
    assert r.status_code == 200, r.text
    ls = {x["emp"]: x for x in _lids(c)["lideres"]}
    assert ls["88514"]["origen"] == "manual" and ls["88514"]["mail"] == "rodrigo.c@grupocsi.com"
    assert [k["slug"] for k in ls["88514"]["campanas"]] == ["conekta"]               # sigue cubriendo Conekta
    assert c.post("/api/campanas/lideres/editar", json={"emp": "88514", "ent": "08:00", "sal": "17:00", "desde": "2026-11-02"}).status_code == 200
    assert baja(c, "88514").status_code == 200                                      # baja en Liderazgo y en la hoja de Conekta a la vez
    j = _lids(c)
    assert "88514" not in {x["emp"] for x in j["lideres"]} and "88514" in {x["emp"] for x in j["bajas"]}
    assert c.post("/api/campanas/lideres/reactivar", json={"emp": "88514"}).status_code == 200
    assert "88514" in {x["emp"] for x in _lids(c)["lideres"]}


def test_asignar_y_quitar_campana_a_una_persona_de_liderazgo(base):
    assert crear().status_code == 200
    c = cl()
    assert c.post("/api/campanas/lideres/alta", json=MARIANA).status_code == 200
    assert c.post("/api/campanas/lideres/alta", json=ADMIN).status_code == 200
    def asigna(emp, camp, rol="supervisor", accion="asignar"):
        return c.post("/api/campanas/lideres/campana", json={"emp": emp, "campana": camp, "rol": rol, "accion": accion})
    assert asigna("300002", "getnetonboarding").status_code == 409                    # sin correo no se puede asignar: se completa con el lápiz
    assert asigna("300001", "getnetonboarding", rol="agente").status_code == 409
    assert asigna("300001", "noexiste").status_code == 404
    r = asigna("300001", "getnetonboarding")
    assert r.status_code == 200, r.text
    ls = {x["emp"]: x for x in _lids(c)["lideres"]}
    assert [k["slug"] for k in ls["300001"]["campanas"]] == ["getnetonboarding"] and ls["300001"]["campanas"][0]["rol"] == "supervisor"
    eq = {p["emp"]: p for p in c.get("/api/campanas/getnetonboarding/personal").json()["personal"]}
    assert eq["300001"]["rol"] == "supervisor" and eq["300001"]["mail"] == "mariana.ruiz@grupocsi.com"
    assert asigna("300001", "getnetonboarding").status_code == 409                    # ya está
    assert asigna("300001", "getnetonboarding", accion="quitar").status_code == 200
    ls = {x["emp"]: x for x in _lids(c)["lideres"]}
    assert ls["300001"]["campanas"] == []                                              # sigue en Liderazgo (alta manual), sin campaña
    assert asigna("300001", "getnetonboarding", rol="team_leader").status_code == 200   # vuelve: se reactiva su fila, no se duplica
    eq = {p["emp"]: p for p in c.get("/api/campanas/getnetonboarding/personal").json()["personal"]}
    assert "baja" not in eq["300001"] or not eq["300001"]["baja"]
    assert asigna("300001", "getnetonboarding", accion="quitar").status_code == 200
    assert cl("sup@example.com", "Supervisor").post("/api/campanas/lideres/campana", json={"emp": "300001", "campana": "getnetonboarding", "rol": "supervisor", "accion": "asignar"}).status_code == 403


def test_asignar_a_conekta_y_quitar(base, monkeypatch, tmp_path):
    conekta_con_rodrigo(monkeypatch, tmp_path)
    c = cl()
    assert c.post("/api/campanas/lideres/alta", json=MARIANA).status_code == 200
    r = c.post("/api/campanas/lideres/campana", json={"emp": "300001", "campana": "conekta", "rol": "supervisor", "accion": "asignar"})
    assert r.status_code == 200, r.text
    ls = {x["emp"]: x for x in _lids(c)["lideres"]}
    assert ls["300001"]["campanas"] == [{"slug": "conekta", "nombre": "Conekta", "rol": "supervisor", "asignada": True}]
    from app.asistencia import permisos
    assert any("Mariana" in x or "mariana" in x for x in permisos.supervisores("conekta"))   # ya puede modificar la asistencia de Conekta
    # el supervisor que viene de la hoja no se «quita» de Conekta: se da de baja
    assert c.post("/api/campanas/lideres/campana", json={"emp": "88514", "campana": "conekta", "accion": "quitar"}).status_code == 409
    assert c.post("/api/campanas/lideres/campana", json={"emp": "300001", "campana": "conekta", "accion": "quitar"}).status_code == 200
    assert {x["emp"]: x for x in _lids(c)["lideres"]}["300001"]["campanas"] == []
    assert baja(c, "300001").status_code == 200


def test_el_lider_de_conekta_no_se_asigna_a_otra_campana_de_dash(base, monkeypatch, tmp_path):
    conekta_con_rodrigo(monkeypatch, tmp_path)
    assert crear().status_code == 200
    r = cl().post("/api/campanas/lideres/campana", json={"emp": "88514", "campana": "getnetonboarding", "rol": "supervisor", "accion": "asignar"})
    assert r.status_code == 409
