"""Parche 18.12: cambio de campaña, permiso de retroalimentaciones, nombre y número de los agentes de la hoja de Conekta, y diagnóstico de checadas."""
import datetime as dt
import json
import os

from app.asistencia import permisos
from app.auxiliares import roster
from app.campanas import conekta, store as cs
from app.checadas import diagnostico, mapping
from app.guardias import agentes
from app.routers import dashboard as dash_mod
from tests.test_campanas import FILAS, CAMP, base, cl, crear, JEREMY, RAMSES  # noqa: F401
from tests.test_equipo_conekta import datos, equipo
from tests.test_guardia import entorno  # noqa: F401  (fixture autouse)

IR = {"nombre": "Ingersoll Rand Leads", "cliente": "Ingersoll Rand", "tipo": "LEADGEN", "descripcion": "Leads", "inicio": "2026-10-01", "plantilla_contratada": "2"}
FILAS_IR = [
    {"_fila": 2, "emp": "300001", "pat": "Torres", "mat": "Gil", "nom": "Mónica", "rol": "Supervisor", "mail": "monica.torres@grupocsi.com", "ent": "09:00", "sal": "18:00"},
    {"_fila": 3, "emp": "300002", "pat": "Cruz", "mat": "Mora", "nom": "Pablo", "rol": "Agente", "ing": "2026-10-05", "ent": "09:00", "sal": "18:00", "ci": "14:00", "cf": "15:00"},
]
GN, SLUG_IR = "getnetonboarding", "ingersollrandleads"


def dos(c=None):
    c = c or cl()
    assert crear(c).status_code == 200
    assert crear(c, filas=FILAS_IR, campana=IR).status_code == 200
    return c


def pers(c, slug):
    return {p["emp"]: p for p in c.get(f"/api/campanas/{slug}/personal").json()["personal"]}


# ---------------------------------------------------------------- cambio de campaña
def test_cambiar_de_campana_saca_de_una_y_mete_en_la_otra(base):
    c = dos()
    c.post(f"/api/campanas/{GN}/editar", json={"emp": "200003", "ent": "07:00", "sal": "16:00", "ci": "11:00", "cf": "12:00", "desde": "2026-11-04"})
    r = c.post(f"/api/campanas/{GN}/editar", json={"emp": "200003", "campana_nueva": SLUG_IR})
    assert r.status_code == 200, r.text
    assert "campana" in r.json()["cambio"] and len(r.json()["lotes"]) == 2
    assert "200003" not in pers(c, GN)
    p = pers(c, SLUG_IR)["200003"]
    assert p["dn"] == "Ana Lucía Soto" and p["ent"] == "07:00" and [x["desde"] for x in p["hh"]] == ["", "2026-11-04"]      # conserva su horario y su historia
    assert cs.campana_de("200003") == SLUG_IR
    assert "200003" in mapping.nums_de(SLUG_IR) and "200003" not in mapping.nums_de(GN)                                     # el biométrico la busca en la campaña nueva


def test_el_cambio_de_campana_se_ve_en_el_historial_y_se_deshace_completo(base):
    c = dos()
    r = c.post(f"/api/campanas/{GN}/editar", json={"emp": "200003", "campana_nueva": SLUG_IR})
    destino = r.json()["lote"]
    lotes = c.get("/api/bitacora/historial").json()["lotes"]
    l = next(x for x in lotes if x["id"] == destino)
    assert "de Getnet Onboarding a Ingersoll Rand Leads" in l["detalle"]
    assert c.post(f"/api/bitacora/lotes/{destino}/deshacer").status_code == 200
    assert "200003" in pers(c, GN) and "200003" not in pers(c, SLUG_IR)                                                        # los dos lados vuelven juntos
    # y de nuevo, deshaciendo por el lado de origen
    r = c.post(f"/api/campanas/{GN}/editar", json={"emp": "200003", "campana_nueva": SLUG_IR})
    origen = r.json()["lotes"][0]
    assert c.post(f"/api/bitacora/lotes/{origen}/deshacer").status_code == 200
    assert "200003" in pers(c, GN) and "200003" not in pers(c, SLUG_IR)


def test_cambio_de_campana_validaciones(base):
    c = dos()
    url = f"/api/campanas/{GN}/editar"
    assert c.post(url, json={"emp": "200003", "campana_nueva": "noexiste"}).status_code == 409
    assert c.post(url, json={"emp": "200003", "campana_nueva": "conekta"}).status_code == 409                                  # a Conekta se pasa con un alta allá
    assert c.post(url, json={"emp": "200003", "campana_nueva": GN, "nom": "Ana Lucía María"}).status_code == 200              # «misma campaña» = solo edita
    assert "200003" in pers(c, GN)
    assert cl("sup@example.com", "Supervisor").post(url, json={"emp": "200003", "campana_nueva": SLUG_IR}).status_code == 403


def test_no_se_puede_dejar_a_la_campana_sin_agentes_ni_supervisor(base):
    c = cl(); assert crear(c).status_code == 200
    assert crear(c, filas=[dict(FILAS_IR[1], emp="300090")], campana=dict(IR, nombre="Solo Uno")).status_code == 200
    assert crear(c, filas=FILAS_IR, campana=IR).status_code == 200
    r = c.post("/api/campanas/solouno/editar", json={"emp": "300090", "campana_nueva": SLUG_IR})
    assert r.status_code == 409 and "sin ningún Agente" in r.json()["detail"]
    assert "300090" in pers(c, "solouno")


def test_la_posicion_se_valida_contra_la_campana_de_destino(base):
    c = cl(); crear(c)
    filas = [FILAS_IR[0], dict(FILAS_IR[1], pos="Cierre")]
    assert crear(c, filas=filas, campana=dict(IR, posiciones=["Leads", "Cierre"])).status_code == 200
    url = f"/api/campanas/{GN}/editar"
    assert c.post(url, json={"emp": "200003", "campana_nueva": SLUG_IR}).status_code == 409                                  # el destino pide posición
    assert c.post(url, json={"emp": "200003", "campana_nueva": SLUG_IR, "pos": ["Leads"]}).status_code == 200
    assert pers(c, SLUG_IR)["200003"]["pos"] == ["Leads"]


def test_el_lider_se_puede_cambiar_de_campana_si_no_esta_en_otra(base):
    c = dos()
    r = c.post(f"/api/campanas/{GN}/editar", json={"emp": "200002", "campana_nueva": SLUG_IR})
    assert r.status_code == 200, r.text
    assert "200002" in pers(c, SLUG_IR) and "200002" not in pers(c, GN)


# ---------------------------------------------------------------- permiso de retroalimentaciones
def sesion(correo, nombre):
    return {"perfil": "Supervisor", "correo": correo, "nombre": nombre}


def test_direccion_quita_y_da_el_permiso_de_retros(base, monkeypatch):
    monkeypatch.setenv("ASISTENCIA_RESTRINGIR_SUPERVISOR", "on")
    c = dos()
    laura = sesion("laura.salas@grupocsi.com", "Laura Salas Vega")
    assert permisos.puede_modificar(GN, laura)                                                                               # ya podía por ser Team Leader del layout
    lid = pers(c, GN)["200002"]
    assert lid["retros"] == {"puede": True, "explicito": None}
    r = c.post("/api/campanas/permisos/retros", json={"emp": "200002", "valor": False})
    assert r.status_code == 200, r.text
    assert not permisos.puede_modificar(GN, laura) and pers(c, GN)["200002"]["retros"] == {"puede": False, "explicito": False}
    assert permisos.puede_modificar(GN, sesion("daniel.rivera@grupocsi.com", "Daniel Rivera Molina"))                       # los demás siguen igual
    assert c.post("/api/campanas/permisos/retros", json={"emp": "200002", "valor": True}).status_code == 200
    assert permisos.puede_modificar(GN, laura) and pers(c, GN)["200002"]["retros"]["explicito"] is True


def test_el_permiso_no_aplica_a_agentes_ni_a_gente_sin_campana_y_es_solo_de_direccion(base):
    c = dos()
    assert c.post("/api/campanas/permisos/retros", json={"emp": "200003", "valor": True}).status_code == 404                # agente: no está en Liderazgo
    assert c.post("/api/campanas/permisos/retros", json={"emp": "999999", "valor": True}).status_code == 404
    assert cl("sup@example.com", "Supervisor").post("/api/campanas/permisos/retros", json={"emp": "200002", "valor": True}).status_code == 403
    assert c.post("/api/campanas/permisos/retros", json={"emp": "200002", "valor": True, "mail": "malo"}).status_code == 409


def test_el_permiso_se_deshace_desde_el_historial(base, monkeypatch):
    monkeypatch.setenv("ASISTENCIA_RESTRINGIR_SUPERVISOR", "on")
    c = dos()
    r = c.post("/api/campanas/permisos/retros", json={"emp": "200002", "valor": False})
    lid = r.json()["lotes"][0]
    assert c.post(f"/api/bitacora/lotes/{lid}/deshacer").status_code == 200
    assert permisos.puede_modificar(GN, sesion("laura.salas@grupocsi.com", "Laura Salas Vega"))


def test_un_team_leader_de_la_hoja_en_ingles_tambien_cuenta(base, monkeypatch):
    monkeypatch.setenv("ASISTENCIA_RESTRINGIR_SUPERVISOR", "on")
    datos()
    ruta = os.environ["PERIOD_DATA_PATH"]
    d = json.load(open(ruta, encoding="utf-8"))
    d["agentes_numeros"].append({"num": "70001", "nombre": "Mariana Prieto Luna", "activo": True, "rol": "Team Leader"})
    json.dump(d, open(ruta, "w", encoding="utf-8"))
    assert permisos.puede_modificar("conekta", sesion("mariana.prieto@grupocsi.com", "Mariana Prieto Luna"))
    c = cl()
    mar = next(x for x in c.get("/api/campanas/lideres").json()["lideres"] if x["emp"] == "70001")
    assert mar["rol"] == "team_leader" and mar["retros"]["puede"] is True and mar["retros"]["aplica"] is True
    assert c.post("/api/campanas/permisos/retros", json={"emp": "70001", "valor": False, "campana": "conekta"}).status_code == 200
    assert not permisos.puede_modificar("conekta", sesion("mariana.prieto@grupocsi.com", "Mariana Prieto Luna"))


# ---------------------------------------------------------------- agentes de la hoja de Conekta: nombre y número desde el dash
def test_renombrar_a_un_agente_de_la_hoja_cambia_lo_que_ve_el_dash_pero_no_la_hoja(base):
    datos(); c = cl()
    r = c.post("/api/campanas/conekta/editar", json={"emp": "44591", "nuevo_emp": "44599", "nom": "Luis Alberto"})
    assert r.status_code == 200, r.text
    e = equipo(c)
    assert "44591" not in e and e["44599"]["dn"] == "Gómez Ruiz Luis Alberto" and e["44599"]["alias"] == "Gómez Ruiz Luis"
    payload = dash_mod.get_period_payload_for_profile(dash_mod.Perfil.DIRECCION)
    assert all(x["nombre"] != "Gómez Ruiz Luis" for x in payload["periods"]["2026-11"]["produccion"]["agentes"])
    assert payload["periods"]["2026-11"]["produccion"]["agentes"][0]["nombre"] == "Gómez Ruiz Luis Alberto"
    assert payload["periods"]["2026-11"]["calidad"]["ranking"][0]["nombre"] == "Gómez Ruiz Luis Alberto"                      # las filas que traen solo el nombre de la hoja también
    assert "44599" in mapping.conekta_nums() and "44591" not in mapping.conekta_nums()                                       # el biométrico se busca con el número nuevo
    crudo = json.load(open(os.environ["PERIOD_DATA_PATH"], encoding="utf-8"))
    assert crudo["agentes_numeros"][1]["num"] == "44591"                                                                      # el archivo de la bitácora queda intacto


def test_editar_el_horario_despues_de_renombrar_conserva_el_nombre_nuevo(base):
    datos(); c = cl()
    c.post("/api/campanas/conekta/editar", json={"emp": "44591", "nuevo_emp": "44599"})
    r = c.post("/api/campanas/conekta/editar", json={"emp": "44599", "ent": "07:00", "sal": "16:00", "desde": "2026-11-09"})
    assert r.status_code == 200, r.text
    p = equipo(c)["44599"]
    assert p["alias"] == "Gómez Ruiz Luis" and p["ent"] == "07:00" and p["hh"][0]["ent"] == "10:00"


def test_renombrar_se_deshace_y_el_numero_nuevo_no_puede_ser_de_otro(base):
    datos(); c = cl()
    assert c.post("/api/campanas/conekta/editar", json={"emp": "44591", "nuevo_emp": "88514"}).status_code == 409
    r = c.post("/api/campanas/conekta/editar", json={"emp": "44591", "nuevo_emp": "44599"})
    assert c.post(f"/api/bitacora/lotes/{r.json()['lote']}/deshacer").status_code in (200, 409)
    conekta.invalidar()
    assert "44591" in equipo(c)


def test_la_hoja_en_vivo_no_revive_el_numero_viejo(base):
    datos(); c = cl()
    c.post("/api/campanas/conekta/editar", json={"emp": "44591", "nuevo_emp": "44599"})
    agentes._VIVA.update(datos={"44591": {"nombre": "Gómez Ruiz Luis", "activo": True}, "88514": {"nombre": "Pérez López Ana María", "activo": True}}, ts=9e12)
    try:
        v = agentes.vigentes()
        assert "44599" in v and "44591" not in v and "88514" in v
    finally:
        agentes._VIVA.update(datos=None, ts=0.0)


def test_los_agentes_de_la_hoja_traen_nombre_partido_y_posicion(base):
    datos(); c = cl()
    e = equipo(c)["44591"]
    assert (e["pat"], e["mat"], e["nom"]) == ("Gómez", "Ruiz", "Luis")
    assert e["pos"] == []                                                                                                     # sin tipo en Producción no inventa una posición


# ---------------------------------------------------------------- diagnóstico de checadas
class FakeApi:
    def __init__(self, dias): self.dias, self.calls = dias, 0
    def asistencia(self, desde, hasta, empresa=None):
        self.calls += 1
        return {"dias": self.dias}


def test_diagnostico_encuentra_el_numero_correcto_en_el_biometrico(base):
    c = dos()
    api = FakeApi([
        {"num": "200055", "nombre": "ANA LUCIA SOTO", "fecha": "2026-11-03", "entrada": "09:01:00"},          # mismo nombre, otro número
        {"num": "200002", "nombre": "Laura Salas Vega", "fecha": "2026-11-03"},
        {"num": "555", "nombre": "Alguien Ajeno Total", "fecha": "2026-11-03"},
    ])
    diagnostico._memo.clear()
    r = diagnostico.revisar(GN, cli=api, hoy=dt.date(2026, 11, 4), forzar=True)
    por = {x["num"]: x for x in r["sin_conexion"]}
    assert r["revisadas"] >= 1 and "200003" in por
    assert por["200003"]["estado"] == "otro_numero" and por["200003"]["candidatos"] == [{"num": "200055", "nombre": "ANA LUCIA SOTO"}]
    assert all("Ajeno" not in str(x) for x in r["sin_conexion"])                                                              # nunca devuelve a personas que no se parecen


def test_diagnostico_distingue_sin_registros_y_desconocida(base):
    c = dos()
    api = FakeApi([{"num": "200003", "nombre": "Soto Ana Lucía", "fecha": "2026-10-20"}])
    diagnostico._memo.clear()
    r = diagnostico.revisar(GN, cli=api, hoy=dt.date(2026, 11, 4), forzar=True)
    assert {x["num"]: x["estado"] for x in r["sin_conexion"]}["200003"] == "sin_registros"
    api2 = FakeApi([])
    diagnostico._memo.clear()
    assert {x["num"]: x["estado"] for x in diagnostico.revisar(GN, cli=api2, hoy=dt.date(2026, 11, 4), forzar=True)["sin_conexion"]}["200003"] == "desconocida"


def test_diagnostico_no_cuenta_a_quien_ya_tiene_datos_y_es_solo_de_direccion(base, monkeypatch):
    c = dos()
    from app.checadas import store as cst
    monkeypatch.setattr(cst, "load_cache", lambda camp: {"days": {"200003": {"2026-11-03": {"e": 540}}}})
    diagnostico._memo.clear()
    api = FakeApi([])
    r = diagnostico.revisar(GN, cli=api, hoy=dt.date(2026, 11, 4), forzar=True)
    assert "200003" not in {x["num"] for x in r["sin_conexion"]} and r["conectadas"] >= 1
    assert cl("sup@example.com", "Supervisor").get(f"/api/checadas/{GN}/diagnostico").status_code == 403


# ---------------------------------------------------------------- Conekta: interruptor de retros y sin cambio de campaña
def test_a_una_persona_de_conekta_no_se_le_cambia_la_campana(base):
    datos(); c = dos()
    r = c.post("/api/campanas/conekta/editar", json={"emp": "44591", "campana_nueva": GN})
    assert r.status_code == 409 and "baja" in r.json()["detail"]


def test_el_equipo_de_conekta_trae_el_estado_de_retros_de_sus_lideres(base):
    datos(); c = dos()
    e = equipo(c)
    assert all("retros" not in p for p in e.values() if p["rol"] == "agente")
