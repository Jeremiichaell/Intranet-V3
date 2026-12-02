"""Campañas desde el dashboard (parches 18.5 y 18.6): alta con layout de personal (rol, posición, horario, correo), validación, bajas, contrato opcional, deshacer y que Auxiliares/Asistencia funcionen en la campaña nueva."""
import datetime as dt
import io
import json

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.auxiliares import store as ax
from app.bitacora import db, models
from app.campanas import plantilla, store as cs
from app.guardias import agentes, cuentas
from app.main import app
from tests.test_asistencia import session_cookie
from tests.test_guardia import PW, agente_http, entorno  # noqa: F401  (entorno: fixture autouse)

JEREMY = "jeremy.resendiz@grupocsi.com"
RAMSES = "ramses.sanchez@grupocsi.com"
D0 = dt.datetime(2026, 11, 3, 15, 0)                      # martes 3-nov-2026 09:00 hora CDMX

CAMP = {"nombre": "Getnet Onboarding", "cliente": "Getnet", "tipo": "GESTDOC", "descripcion": "Validación documental TPV", "inicio": "2026-10-01", "plantilla_contratada": "2"}
FILAS = [
    {"_fila": 2, "emp": "200001", "pat": "Rivera", "mat": "Molina", "nom": "Daniel", "rol": "Supervisor", "mail": "daniel.rivera@grupocsi.com", "ent": "09:00", "sal": "18:00"},
    {"_fila": 3, "emp": "200002", "pat": "Salas", "mat": "Vega", "nom": "Laura", "rol": "Team Leader", "mail": "laura.salas@grupocsi.com", "ent": "09:00", "sal": "18:00"},
    {"_fila": 4, "emp": "200003", "pat": "Soto", "mat": "", "nom": "Ana Lucía", "rol": "Agente", "ing": "2026-10-05", "ent": "09:00", "sal": "18:00", "ci": "14:00", "cf": "15:00"},
    {"_fila": 5, "emp": "200004", "pat": "Pérez", "mat": "Ramos", "nom": "Jorge", "rol": "", "ent": "10:00", "sal": "19:00"},
]
AGENTE = {"emp": "200030", "pat": "Luna", "nom": "Marta", "rol": "Agente", "ent": "09:00", "sal": "18:00"}


@pytest.fixture()
def base(tmp_path, monkeypatch, entorno):  # noqa: F811
    monkeypatch.setenv("BITACORA_DB_URL", "sqlite:///" + str(tmp_path / "bitacora.db"))
    monkeypatch.setenv("AUXILIARES_HOME_EVIDENCIA", "0")
    db.reset()
    models.metadata.create_all(db.engine())
    cs.invalidar()
    ax.reset_engines()
    t = {"v": D0}
    monkeypatch.setattr(ax, "ahora", lambda: t["v"])
    yield t
    ax.reset_engines()
    cs.invalidar()
    db.reset()


def cl(correo=JEREMY, perfil="Dirección"):
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie(correo=correo, perfil=perfil))
    return c


def crear(c=None, filas=None, campana=None, **extra):
    c = c or cl()
    return c.post("/api/campanas/confirmar", json={"modo": "crear", "campana": campana or CAMP, "filas": FILAS if filas is None else filas, "archivo": "getnet.xlsx", **extra})


# ---------------------------------------------------------------- apagado y permisos
def test_sin_base_todo_se_apaga(tmp_path, monkeypatch, entorno):  # noqa: F811
    monkeypatch.delenv("BITACORA_DB_URL", raising=False)
    db.reset(); cs.invalidar()
    r = cl().get("/api/campanas")
    assert r.status_code == 503 and r.json()["detail"]["activo"] is False
    assert cs.definidas() == {} and cs.campana_de("200003") is None


def test_solo_jeremy_y_ramses_crean(base):
    assert crear(cl("sup@example.com", "Supervisor")).status_code == 403
    assert crear(cl("otra.direccion@example.com", "Dirección")).status_code == 403
    assert cl("sup@example.com", "Supervisor").get("/api/campanas/plantilla.xlsx").status_code == 403
    assert cl("sup@example.com", "Supervisor").post("/api/campanas/revisar", json={"modo": "crear", "campana": CAMP, "filas": FILAS}).status_code == 403
    assert crear(cl(RAMSES)).status_code == 200


def test_supervisor_ve_la_lista_pero_no_puede_crear(base):
    assert crear().status_code == 200
    r = cl("sup@example.com", "Supervisor").get("/api/campanas").json()
    assert r["puede_crear"] is False and [c["slug"] for c in r["campanas"]] == ["getnetonboarding"]
    assert cl().get("/api/campanas").json()["puede_crear"] is True


# ---------------------------------------------------------------- plantilla y lectura del Excel
def test_plantilla_se_descarga_y_se_lee_de_vuelta(base):
    r = cl().get("/api/campanas/plantilla.xlsx?nombre=Getnet%20Onboarding")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    cols = [c.value for c in wb["Personal"][1]]
    assert wb.sheetnames == ["Personal", "Instrucciones"] and cols == plantilla.columnas({"nombre": "Getnet Onboarding"}) and "Posición" not in cols and "Correo" in cols
    assert wb["Personal"].cell(row=2, column=6).value == "Getnet Onboarding"                       # la campaña ya viene llena
    ws = wb["Personal"]
    fila = {"No. de Empleado": "200010", "Apellido Paterno": "Luna", "Apellido Materno": "Díaz", "Nombre(s)": "Marta", "Fecha de Ingreso": "2026-10-05", "Rol": "Agente",
            "Hora de Entrada": "09:00", "Hora de Salida": "18:00"}
    for i, h in enumerate(cols, start=1):
        ws.cell(row=5, column=i, value=fila.get(h, ""))
    buf = io.BytesIO(); wb.save(buf)
    j = cl().post("/api/campanas/leer", files={"archivo": ("p.xlsx", buf.getvalue())}).json()
    assert j["ejemplos_omitidos"] == 3 and len(j["filas"]) == 1
    assert j["filas"][0]["emp"] == "200010" and j["filas"][0]["nom"] == "Marta" and j["filas"][0]["ent"] == "09:00"
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": CAMP, "filas": j["filas"]}).json()
    assert r["filas"][0]["st"] == "ok"


def test_plantilla_con_posiciones_las_pide_y_las_ofrece(base):
    r = cl().get("/api/campanas/plantilla.xlsx?nombre=Cobranza&posiciones=Atención,Cobranza&multi=1")
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    cols = [c.value for c in wb["Personal"][1]]
    assert "Posición (principal)" in cols and "Posición 2" in cols and "Posición 3" in cols
    assert any("Atención, Cobranza" in (c.value or "") for row in wb["Instrucciones"].iter_rows() for c in row)


def test_leer_rechaza_archivos_raros(base):
    assert cl().post("/api/campanas/leer", files={"archivo": ("x.xlsx", b"no es excel")}).status_code == 400


# ---------------------------------------------------------------- validación del layout
def test_revisar_marca_cada_problema(base):
    ok = {"pat": "Soto", "nom": "Ana", "rol": "Agente", "ent": "09:00", "sal": "18:00"}
    malas = [
        {**ok, "emp": "88514"},                                                       # ya es de Conekta
        {**ok, "emp": "200003"},
        {**ok, "emp": "200003"},                                                      # repetido en el archivo
        {**ok, "emp": "12"},
        {**ok, "emp": "200005", "pat": ""},
        {**ok, "emp": "200006", "rol": "Jefa"},
        {**ok, "emp": "200007", "ent": "", "sal": ""},                                # sin horario
        {**ok, "emp": "200008", "ent": "25:00"},
        {**ok, "emp": "200009", "sal": "08:00"},
        {**ok, "emp": "200010", "ci": "07:00", "cf": "08:00"},                        # comida fuera del turno
        {**ok, "emp": "200011", "ci": "14:00"},                                       # comida a medias
        {**ok, "emp": "200012", "ing": "mañana"},
        {**ok, "emp": "200013", "rol": "Administrativo"},                             # va en Liderazgo y administración
    ]
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": CAMP, "filas": malas}).json()
    assert [f["st"] for f in r["filas"]] == ["error", "ok"] + ["error"] * 11                  # la primera aparición de 200003 sí es válida
    t = [" ".join(f["er"]) for f in r["filas"]]
    assert "Conekta" in t[0] and "repetido" in t[2] and "dígitos" in t[3] and "paterno" in t[4] and "Rol" in t[5]
    assert "entrada" in t[6] and "salida" in t[6] and "HH:MM" in t[7] and "después" in t[8] and "turno" in t[9] and "inicio y fin" in t[10]
    assert "Fecha de ingreso" in t[11] and "Liderazgo" in t[12]


def test_correo_de_lideres_es_obligatorio_y_unico(base):
    base_l = {"pat": "Rivera", "nom": "Daniel", "rol": "Supervisor", "ent": "09:00", "sal": "18:00"}
    filas = [{**base_l, "emp": "200001"},                                                                                                    # sin correo
             {**base_l, "emp": "200002", "mail": "no-es-correo"},
             {**base_l, "emp": "200003", "mail": "dos@grupocsi.com"},
             {**base_l, "emp": "200004", "mail": "dos@grupocsi.com"},                                                                        # correo repetido
             {**base_l, "emp": "200005", "mail": "cinco@grupocsi.com", "ci": "14:00", "cf": "15:00"}]                                        # los líderes no marcan comida
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": CAMP, "filas": filas}).json()
    st = [f["st"] for f in r["filas"]]
    assert st == ["error", "error", "ok", "error", "aviso"]
    assert "correo" in " ".join(r["filas"][0]["er"]).lower() and "formato" in " ".join(r["filas"][1]["er"]) and "otra fila" in " ".join(r["filas"][3]["er"])
    assert "comida" in " ".join(r["filas"][4]["av"])


def test_agentes_no_necesitan_correo_y_la_salida_es_obligatoria(base):
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": CAMP, "filas": FILAS}).json()
    assert [f["st"] for f in r["filas"]] == ["ok"] * 4 and r["filas"][3]["horario"] == "10:00–19:00"
    assert r["roles"]["agentes"] == 2 and r["roles"]["team_leaders"] == 1 and r["roles"]["supervisores"] == 1 and r["roles"]["avisos"] == []
    sin_salida = [{**FILAS[3], "sal": ""}]
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": CAMP, "filas": sin_salida}).json()
    assert r["filas"][0]["st"] == "error" and "salida" in " ".join(r["filas"][0]["er"])


def test_revisar_avisos_de_supervisor_y_plantilla(base):
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": {**CAMP, "plantilla_contratada": "1"}, "filas": FILAS[1:]}).json()
    assert any("Supervisor" in a for a in r["roles"]["avisos"]) and any("plantilla contratada es 1" in a for a in r["roles"]["avisos"])


def test_una_campana_necesita_un_agente_o_un_supervisor(base):
    solo_tl = [FILAS[1]]
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": CAMP, "filas": solo_tl}).json()
    assert "al menos un Agente o un Supervisor" in r["conteo"]["bloq"]
    assert crear(filas=solo_tl).status_code == 409
    assert crear(filas=[]).status_code == 409                                                               # ya no se crea sin personal
    assert crear(filas=[FILAS[2]]).status_code == 200                                                       # un agente solo basta
    assert crear(campana={**CAMP, "nombre": "Otra Campaña"}, filas=[FILAS[0]] if False else [{**FILAS[0], "emp": "200090", "mail": "otro@grupocsi.com"}]).status_code == 200      # un supervisor solo basta


# ---------------------------------------------------------------- posiciones
CAMP_POS = {**CAMP, "nombre": "Cobranza Mixta", "posiciones": ["Atención", "Cobranza"], "multi": False}


def test_posiciones_son_de_la_campana_y_solo_para_agentes(base):
    filas = [{**FILAS[2], "emp": "200050", "pos": "Atención"},
             {**FILAS[2], "emp": "200051"},                                              # falta la posición
             {**FILAS[2], "emp": "200052", "pos": "Soporte"},                           # no existe
             {**FILAS[2], "emp": "200053", "pos": "atención"},                           # mayúsculas no importan
             {**FILAS[2], "emp": "200054", "pos": "Atención, Cobranza"},                # una sola posición
             {**FILAS[0], "emp": "200055", "mail": "x@grupocsi.com", "pos": "Atención"}]   # a un líder se le ignora
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": CAMP_POS, "filas": filas}).json()
    assert [f["st"] for f in r["filas"]] == ["ok", "error", "error", "ok", "error", "aviso"]
    assert "Falta la posición" in r["filas"][1]["er"][0] and "no existe" in r["filas"][2]["er"][0] and "una sola posición" in r["filas"][4]["er"][0]
    assert crear(campana=CAMP_POS, filas=filas[:1] + filas[3:4]).status_code == 200
    p = {x["emp"]: x for x in cs.personal("cobranzamixta")}
    assert p["200050"]["pos"] == ["Atención"] and p["200053"]["pos"] == ["Atención"]


def test_agente_que_rota_lleva_varias_posiciones(base):
    c = {**CAMP_POS, "nombre": "Rotativa", "multi": True}
    fila = {**FILAS[2], "emp": "200060", "pos": "Cobranza", "pos2": "Atención"}
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": c, "filas": [fila]}).json()
    assert r["filas"][0]["st"] == "ok" and r["filas"][0]["pos"] == "Cobranza, Atención"
    assert crear(campana=c, filas=[fila]).status_code == 200
    assert cs.personal("rotativa")[0]["pos"] == ["Cobranza", "Atención"]


def test_campana_sin_posiciones_ignora_la_columna(base):
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": CAMP, "filas": [{**FILAS[2], "pos": "Lo que sea"}]}).json()
    assert r["filas"][0]["st"] == "aviso" and "no tiene posiciones" in r["filas"][0]["av"][0]


@pytest.mark.parametrize("mala,texto", [
    ({"nombre": ""}, "nombre"), ({"nombre": "ab"}, "3 a 60"), ({"nombre": "Conekta"}, "reservado"), ({"nombre": "Liderazgo"}, "reservado"), ({"nombre": "Líder"}, "reservado"), ({"tipo": "XX"}, "Tipo de proyecto"),
    ({"inicio": "ayer"}, "Inicio de operación"), ({"plantilla_contratada": "mucha"}, "Plantilla"), ({"descripcion": "x" * 301}, "300"),
    ({"posiciones": ["Supervisor"]}, "es un rol"), ({"posiciones": ["x" * 41]}, "40 caracteres")])
def test_campana_invalida(base, mala, texto):
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": {**CAMP, **mala}, "filas": []}).json()
    assert r["campana"] is None and any(texto in e for e in r["campana_er"])
    assert crear(campana={**CAMP, **mala}).status_code == 409


# ---------------------------------------------------------------- contrato opcional
def test_sin_contrato_se_crea_con_aviso(base):
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": CAMP, "filas": FILAS}).json()
    assert r["campana"]["contrato"] is None and any("Sin contrato" in a for a in r["campana_av"])
    assert crear().status_code == 200
    assert cl().get("/api/campanas").json()["campanas"][0]["contrato"] is None


def test_con_contrato_pide_vigencia(base):
    con = {**CAMP, "contrato": {"archivo": "Contrato_Getnet.pdf", "subido": "2026-10-01"}}
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": con, "filas": FILAS}).json()
    assert r["campana"] is None and any("inicio de vigencia" in e for e in r["campana_er"]) and any("fin de vigencia" in e for e in r["campana_er"])
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": {**con, "inicio_contrato": "2026-10-01", "fin_contrato": "2026-09-01"}, "filas": FILAS}).json()
    assert any("posterior" in e for e in r["campana_er"])
    ok = {**con, "inicio_contrato": "2026-10-01", "indefinido": True}
    assert crear(campana=ok).status_code == 200
    c = cl().get("/api/campanas").json()["campanas"][0]
    assert c["contrato"]["archivo"] == "Contrato_Getnet.pdf" and c["indefinido"] is True and c["fin_contrato"] is None


def test_subir_el_contrato_despues_cambia_la_configuracion(base):
    crear()
    r = cl().post("/api/campanas/getnetonboarding/config", json={"contrato": {"archivo": "Contrato.pdf"}, "inicio_contrato": "2026-10-01", "fin_contrato": "2027-09-30", "plantilla_contratada": "5"})
    assert r.status_code == 200, r.text
    c = cl().get("/api/campanas").json()["campanas"][0]
    assert c["contrato"]["archivo"] == "Contrato.pdf" and c["fin_contrato"] == "2027-09-30" and c["plantilla_contratada"] == 5 and c["agentes"] == 2
    crear(campana={**CAMP, "nombre": "Sin Vigencia"}, filas=[{**AGENTE, "emp": "200080"}])
    assert cl().post("/api/campanas/sinvigencia/config", json={"contrato": {"archivo": "x.pdf"}}).status_code == 409                 # contrato sin vigencia
    assert cl("sup@example.com", "Supervisor").post("/api/campanas/getnetonboarding/config", json={"plantilla_contratada": "3"}).status_code == 403


def test_agregar_posiciones_y_no_quitar_las_que_se_usan(base):
    crear(campana=CAMP_POS, filas=[{**FILAS[2], "pos": "Atención"}])
    assert cl().post("/api/campanas/cobranzamixta/config", json={"posiciones": ["Atención", "Cobranza", "Back Office"]}).status_code == 200
    assert cl().get("/api/campanas").json()["campanas"][0]["posiciones"] == ["Atención", "Cobranza", "Back Office"]
    r = cl().post("/api/campanas/cobranzamixta/config", json={"posiciones": ["Cobranza"]})
    assert r.status_code == 409 and "atención" in r.json()["detail"].lower()
    assert cl().post("/api/campanas/cobranzamixta/config", json={"posiciones": ["Atención"]}).status_code == 200


def test_el_cambio_de_configuracion_se_deshace_sin_borrar_la_campana(base):
    crear()
    cl().post("/api/campanas/getnetonboarding/config", json={"plantilla_contratada": "9"})
    h = cl().get("/api/bitacora/historial").json()["lotes"]
    cambios = [l for l in h if l["modulo"] == "campana"]
    assert len(cambios) == 2
    nuevo = max(cambios, key=lambda l: l["id"])
    assert cl().post(f"/api/bitacora/lotes/{nuevo['id']}/deshacer").status_code == 200
    assert "getnetonboarding" in cs.definidas() and cs.definidas()["getnetonboarding"]["plantilla_contratada"] == 2
    primero = min(cambios, key=lambda l: l["id"])
    assert cl().post(f"/api/bitacora/lotes/{primero['id']}/deshacer").status_code == 200 and cs.definidas() == {}


# ---------------------------------------------------------------- crear
def test_crear_guarda_campana_y_personal(base):
    r = crear()
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["slug"] == "getnetonboarding" and j["cargadas"] == 4 and len(j["lotes"]) == 2
    lista = cl("sup@example.com", "Supervisor").get("/api/campanas").json()["campanas"]
    assert lista[0]["nombre"] == "Getnet Onboarding" and lista[0]["agentes"] == 2 and lista[0]["team_leaders"] == 1 and lista[0]["supervisores"] == 1
    assert lista[0]["plantilla_contratada"] == 2 and lista[0]["inicio"] == "2026-10-01" and lista[0]["inicio_operacion"] == "2026-10-01"
    p = cl("sup@example.com", "Supervisor").get("/api/campanas/getnetonboarding/personal").json()["personal"]
    assert [x["rol"] for x in p] == ["supervisor", "team_leader", "agente", "agente"]
    assert p[2]["cn"] == "Soto Ana Lucía" and p[2]["dn"] == "Ana Lucía Soto" and p[2]["ing"] == "2026-10-05" and p[0]["mail"] == "daniel.rivera@grupocsi.com"
    assert p[2]["conexion"] == {"bio": False, "usr": None} and p[3]["ing"] == "2026-10-01"                                     # sin ingreso: el inicio de operación
    assert cl().get("/api/campanas/noexiste/personal").status_code == 404


def test_no_se_crea_dos_veces_ni_con_gente_de_otra_campana(base):
    assert crear().status_code == 200
    r = crear()
    assert r.status_code == 409 and "Ya existe" in r.json()["detail"]["mensaje"]
    otra = {**CAMP, "nombre": "Global Payments"}
    assert crear(campana=otra, filas=[FILAS[2]]).status_code == 409
    rev = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": otra, "filas": [FILAS[2]]}).json()
    assert rev["filas"][0]["st"] == "error" and "otra campaña (getnetonboarding)" in rev["filas"][0]["er"][0]


def test_un_lider_puede_estar_en_dos_campanas_con_el_mismo_numero(base):
    crear()
    otra = {**CAMP, "nombre": "Global Payments"}
    lider = {**FILAS[0]}                                                                                   # el supervisor 200001 de Getnet
    agente_ajeno = {**FILAS[0], "emp": "200003", "rol": "Agente"}
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": otra, "filas": [lider, FILAS[2]]}).json()
    assert r["filas"][0]["st"] == "aviso" and "se suma también" in r["filas"][0]["av"][0]
    assert r["filas"][1]["st"] == "error"                                                                  # el agente 200003 sí es de Getnet y es agente: no se comparte
    assert crear(campana=otra, filas=[lider, {**AGENTE, "emp": "200031"}]).status_code == 200
    assert {x["emp"] for x in cs.personal("globalpayments") if x["rol"] == "supervisor"} == {"200001"}
    assert cs.agentes_de("globalpayments")[0]["emp"] == "200031"
    rev = cl().post("/api/campanas/revisar", json={"modo": "personal", "slug": "globalpayments", "filas": [agente_ajeno]}).json()
    assert rev["filas"][0]["st"] == "error"


def test_un_agente_no_puede_ser_lider_en_otra_campana(base):
    crear()
    otra = {**CAMP, "nombre": "Global Payments"}
    como_sup = {**FILAS[2], "rol": "Supervisor", "mail": "ana@grupocsi.com"}
    r = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": otra, "filas": [como_sup]}).json()
    assert r["filas"][0]["st"] == "error" and "otra campaña" in r["filas"][0]["er"][0]


def test_error_bloquea_por_omision_al_crear_pero_no_al_sumar(base):
    filas = FILAS + [{**AGENTE, "emp": "88514"}]
    r = crear(filas=filas)
    assert r.status_code == 409 and "error" in r.json()["detail"]["mensaje"].lower()
    assert crear(filas=filas, err="buenas").status_code == 200


def test_sumar_y_actualizar_personal(base):
    crear()
    r = cl().post("/api/campanas/revisar", json={"modo": "personal", "slug": "getnetonboarding", "filas": [AGENTE, FILAS[2]]}).json()
    assert [f["st"] for f in r["filas"]] == ["ok", "existe"] and r["roles"]["agentes"] == 3
    assert cl().post("/api/campanas/confirmar", json={"modo": "personal", "slug": "getnetonboarding", "filas": [AGENTE, FILAS[2]]}).json()["cargadas"] == 1
    cambio = {**FILAS[2], "ent": "08:00", "sal": "17:00", "ci": "", "cf": ""}
    assert cl().post("/api/campanas/confirmar", json={"modo": "personal", "slug": "getnetonboarding", "filas": [cambio]}).status_code == 409    # ya existe y se omite
    r = cl().post("/api/campanas/confirmar", json={"modo": "personal", "slug": "getnetonboarding", "filas": [cambio], "dup": "actualizar"})
    assert r.status_code == 200
    p = {x["emp"]: x for x in cs.personal("getnetonboarding")}
    assert p["200003"]["ent"] == "08:00" and "200030" in p and len(p) == 5
    assert cl().post("/api/campanas/revisar", json={"modo": "personal", "slug": "nope", "filas": []}).status_code == 404


# ---------------------------------------------------------------- bajas
def _baja(emp, c=None, **kw):
    c = c or cl()
    return c.post("/api/campanas/getnetonboarding/baja", json={"emp": emp, "fecha": "2026-11-02", "motivo": "Renuncia voluntaria", **kw})


def test_baja_saca_a_la_persona_de_todo_y_el_numero_queda_reservado(base):
    crear()
    assert agentes.vigente("200004") is None
    r = _baja("200004")
    assert r.status_code == 200 and r.json()["baja"]["alcance"] == "empresa"
    assert {p["emp"] for p in cs.personal("getnetonboarding")} == {"200001", "200002", "200003"}
    todos = {p["emp"]: p for p in cs.personal("getnetonboarding", con_bajas=True)}
    assert todos["200004"]["baja"]["motivo"] == "Renuncia voluntaria" and "200004" not in {a["emp"] for a in cs.agentes_de("getnetonboarding")}
    assert cl().get("/api/campanas").json()["campanas"][0]["agentes"] == 1
    p = cl().get("/api/campanas/getnetonboarding/personal").json()["personal"]
    assert [x["emp"] for x in p if x.get("baja")] == ["200004"]
    otra = {**CAMP, "nombre": "Global Payments"}
    rev = cl().post("/api/campanas/revisar", json={"modo": "crear", "campana": otra, "filas": [{**FILAS[3], "ent": "10:00"}]}).json()
    assert rev["filas"][0]["st"] == "error"                                                              # el número sigue reservado
    p4 = cs.personal("getnetonboarding", con_bajas=True)
    assert any(x["emp"] == "200004" for x in p4)


def test_baja_se_deshace_desde_el_historial_y_reactiva(base):
    crear()
    lote = _baja("200004").json()["lote"]
    assert "200004" not in {p["emp"] for p in cs.personal("getnetonboarding")}
    assert cl().post(f"/api/bitacora/lotes/{lote}/deshacer").status_code == 200
    assert "200004" in {p["emp"] for p in cs.personal("getnetonboarding")}
    assert cl().post(f"/api/bitacora/lotes/{lote}/deshacer").status_code == 409


def test_baja_validaciones(base):
    crear()
    assert _baja("200004", c=cl("sup@example.com", "Supervisor")).status_code == 403
    assert _baja("999999").status_code == 404
    assert cl().post("/api/campanas/getnetonboarding/baja", json={"emp": "200004", "fecha": "2026-11-02", "motivo": ""}).status_code == 409
    assert cl().post("/api/campanas/getnetonboarding/baja", json={"emp": "200004", "fecha": "2026-09-01", "motivo": "x"}).status_code == 409        # antes de su ingreso (sin ingreso = inicio de operación, 2026-10-01)


def test_la_baja_con_fecha_futura_rige_hasta_ese_dia(base):
    crear()
    fut = dt.date.today() + dt.timedelta(days=3)                                                         # siempre futura, sin depender del día en que corra la prueba
    r = cl().post("/api/campanas/getnetonboarding/baja", json={"emp": "200004", "fecha": fut.isoformat(), "motivo": "Término de contrato"})
    assert r.status_code == 200
    assert "200004" in {p["emp"] for p in cs.personal("getnetonboarding")}                               # todavía no
    assert cs._baja_efectiva("getnetonboarding", "200004", fut + dt.timedelta(days=1)) is not None


def test_no_se_da_de_baja_al_ultimo_agente_o_supervisor(base):
    crear(filas=[FILAS[0], FILAS[1]])                                                                    # un supervisor y un TL
    r = _baja("200001")
    assert r.status_code == 409 and "sin Agentes ni Supervisor" in r.json()["detail"]
    assert _baja("200002").status_code == 200                                                            # el TL sí se puede
    assert crear(campana={**CAMP, "nombre": "Solo Agente"}, filas=[{**FILAS[2], "emp": "200070"}]).status_code == 200
    r = cl().post("/api/campanas/soloagente/baja", json={"emp": "200070", "fecha": "2026-11-02", "motivo": "Renuncia voluntaria"})
    assert r.status_code == 409


def test_baja_de_un_lider_solo_de_una_campana_o_de_la_empresa(base):
    crear()
    otra = {**CAMP, "nombre": "Global Payments"}
    assert crear(campana=otra, filas=[FILAS[0], {**AGENTE, "emp": "200031"}]).status_code == 200      # 200001 supervisa las dos
    r = cl().post("/api/campanas/globalpayments/baja", json={"emp": "200001", "fecha": "2026-11-02", "motivo": "Cambio de campaña", "alcance": "campana"})
    assert r.status_code == 200 and "200001" not in {p["emp"] for p in cs.personal("globalpayments")} and "200001" in {p["emp"] for p in cs.personal("getnetonboarding")}
    r = cl().post("/api/campanas/getnetonboarding/baja", json={"emp": "200001", "fecha": "2026-11-02", "motivo": "Renuncia voluntaria", "alcance": "empresa"})
    assert r.status_code == 200 and "200001" not in {p["emp"] for p in cs.personal("getnetonboarding")}


def test_no_se_deshace_el_unico_lote_de_personal_si_deja_la_campana_sin_responsable(base):
    crear(filas=[FILAS[2]])
    nuevo_tl = {**FILAS[1]}
    lid = cl().post("/api/campanas/confirmar", json={"modo": "personal", "slug": "getnetonboarding", "filas": [nuevo_tl]}).json()["lotes"][0]
    assert cl().post(f"/api/bitacora/lotes/{lid}/deshacer").status_code == 200                       # el TL se quita sin problema
    h = cl().get("/api/bitacora/historial").json()["lotes"]
    personal_lote = next(l for l in h if l["modulo"] == "personal" and l["estado"] == "aplicado")
    r = cl().post(f"/api/bitacora/lotes/{personal_lote['id']}/deshacer")
    assert r.status_code == 409 and "Agente ni Supervisor" in r.json()["detail"]


# ---------------------------------------------------------------- la campaña nueva funciona en Auxiliares y Asistencia
def _agente(num="200003", nombre="Ana Lucía Soto"):
    cuentas.alta(num, nombre, PW)
    cuentas.aprobar(num, "dir@x.com")
    return agente_http(num)


def _checa(num="200003", camp="getnetonboarding", minutos=540):
    """El agente ya checó hoy (3-nov-2026) en el biométrico: Site exige esa checada en toda campaña sincronizada (parche 18.27)."""
    from app.checadas import store as cks
    cks.save_cache(camp, {"days": {}, "names": {}, "semanales": [], "hoy": {"fecha": "2026-11-03", "last_id": 1, "p": {num: [minutos]}}})


def test_el_agente_de_la_campana_nueva_usa_auxiliares(base):
    t = base
    crear()
    assert agentes.vigente("200003") is None and agentes.vigente("200001") is not None            # el agente puede marcar; el supervisor no
    c = _agente()
    y = c.get("/api/auxiliares/yo").json()
    assert y["campana"] == "getnetonboarding" and y["turno"] == "09:00–18:00"
    assert y["site_exige_checada"] is True                                                            # parche 18.27: Site exige la checada en toda campaña sincronizada
    assert c.post("/api/auxiliares/iniciar", json={"modo": "ofi"}).status_code == 409                # sin checada no abre Auxiliares
    _checa()
    r = c.post("/api/auxiliares/iniciar", json={"modo": "ofi"})
    assert r.status_code == 200 and r.json()["mod"] == "ofi"
    for _ in range(30):                                                                               # la pantalla abierta manda un latido por minuto
        t["v"] += dt.timedelta(minutes=1)
        c.post("/api/auxiliares/latido")
    assert c.post("/api/auxiliares/estado", json={"estado": "com"}).status_code == 200
    sup = cl("sup@example.com", "Supervisor")
    hoy = sup.get("/api/auxiliares/getnetonboarding/hoy").json()
    assert hoy["activo"] and {a["num"] for a in hoy["agentes"]} == {"200003", "200004"}
    ana = next(a for a in hoy["agentes"] if a["num"] == "200003")
    assert ana["mod"] == "ofi" and [s["s"] for s in ana["segs"]] == ["on", "com"] and ana["tu"] == "09:00–18:00"
    assert next(a for a in hoy["agentes"] if a["num"] == "200004")["tu"] == "10:00–19:00"
    otra = sup.get("/api/auxiliares/conekta/hoy").json()                                              # Conekta no se mezcla con la campaña nueva
    assert "200003" not in {a["num"] for a in otra["agentes"]}
    mes = sup.get("/api/auxiliares/getnetonboarding/mes?mes=2026-11").json()
    assert {p["num"] for p in mes["plantilla"]} == {"200003", "200004"}


def test_un_agente_dado_de_baja_ya_no_puede_marcar(base):
    crear()
    c = _agente()
    assert c.get("/api/auxiliares/yo").status_code == 200
    _baja("200003")
    assert agentes.vigente("200003") is not None                                                      # ya no está en la plantilla
    assert cl("sup@example.com", "Supervisor").get("/api/auxiliares/getnetonboarding/hoy").json()["agentes"] and \
        "200003" not in {a["num"] for a in cl("sup@example.com", "Supervisor").get("/api/auxiliares/getnetonboarding/hoy").json()["agentes"]}


def test_site_en_conekta_sigue_exigiendo_la_checada(base):
    c = agente_http_conekta()
    r = c.post("/api/auxiliares/iniciar", json={"modo": "ofi"})
    assert r.status_code == 409 and "checada" in r.json()["detail"]


def agente_http_conekta():
    cuentas.alta("88514", "Ana Perez", PW)
    cuentas.aprobar("88514", "dir@x.com")
    return agente_http("88514")


def test_campana_sin_dar_de_alta_sigue_sin_auxiliares(base):
    sup = cl("sup@example.com", "Supervisor")
    assert sup.get("/api/auxiliares/getnetonboarding/hoy").status_code == 404
    assert sup.get("/api/asistencia/getnetonboarding").status_code == 404
    crear()
    assert sup.get("/api/auxiliares/getnetonboarding/hoy").status_code == 200
    r = sup.get("/api/asistencia/getnetonboarding")
    assert r.status_code == 200 and r.json()["dataset"] is None


def test_supervisor_y_tl_del_layout_pueden_modificar_su_campana(base):
    from app.asistencia import permisos
    crear()
    nombres = permisos.supervisores("getnetonboarding")
    assert "Daniel Rivera Molina" in nombres and "Laura Salas Vega" in nombres and "Ana Lucía Soto" not in nombres
    assert "daniel.rivera@grupocsi.com" in nombres and "laura.salas@grupocsi.com" in nombres               # también por correo


# ---------------------------------------------------------------- deshacer
def test_deshacer_quita_la_campana_y_el_acceso(base):
    c = cl()
    crear(c)
    assert agentes.vigente("200003") is None
    r = c.post("/api/campanas/getnetonboarding/deshacer")
    assert r.status_code == 200 and r.json()["lotes"] == 2
    assert cl().get("/api/campanas").json()["campanas"] == []
    assert agentes.vigente("200003") is not None and cs.campana_de("200003") is None
    assert crear(c).status_code == 200                                                                # el identificador queda libre


def test_se_elimina_aunque_ya_tenga_movimientos_y_se_avisa_que_se_conservan(base):      # parche 18.15: antes se bloqueaba con 409
    crear()
    c = _agente()
    _checa()
    c.post("/api/auxiliares/iniciar", json={"modo": "ofi"})
    r = cl().post("/api/campanas/getnetonboarding/deshacer")
    assert r.status_code == 200 and "Auxiliares" in (r.json()["conserva"] or "")
    assert "getnetonboarding" not in cs.definidas()
    assert crear().status_code == 200 and "getnetonboarding" in cs.definidas()                  # y se puede volver a crear


def test_deshacer_solo_para_quien_crea(base):
    crear()
    assert cl("sup@example.com", "Supervisor").post("/api/campanas/getnetonboarding/deshacer").status_code == 403


def test_historial_de_jeremy_muestra_las_altas_de_campana_y_las_deshace(base):
    crear()
    h = cl().get("/api/bitacora/historial").json()["lotes"]
    mods = {(l["modulo"], l["campana"]) for l in h}
    assert ("campana", "getnetonboarding") in mods and ("personal", "getnetonboarding") in mods
    assert cl(RAMSES).get("/api/bitacora/historial").status_code == 403                               # el historial sigue siendo solo de Jeremy
    lote = next(l for l in h if l["modulo"] == "campana")
    r = cl().post(f"/api/bitacora/lotes/{lote['id']}/deshacer")
    assert r.status_code == 200 and cs.definidas() == {}
    assert cl().post(f"/api/bitacora/lotes/{lote['id']}/deshacer").status_code == 409


def test_deshacer_un_lote_de_personal_deja_la_campana(base):
    crear()
    lid = cl().post("/api/campanas/confirmar", json={"modo": "personal", "slug": "getnetonboarding", "filas": [AGENTE]}).json()["lotes"][0]
    assert cl().post(f"/api/bitacora/lotes/{lid}/deshacer").status_code == 200
    assert "getnetonboarding" in cs.definidas() and "200030" not in {p["emp"] for p in cs.personal("getnetonboarding")} and len(cs.personal("getnetonboarding")) == 4


def test_lo_cargado_a_conekta_no_se_ve_afectado(base):
    crear()
    assert cs.campana_de("88514") is None and agentes.vigente("88514") is None
    assert {n for n in agentes.de_conekta()} == {"88514", "44591", "90001"}


# ---------------------------------------------------------------- la página del dashboard recibe las campañas
def test_la_pagina_trae_las_campanas_y_quien_puede_crear(base):
    from app.access.profiles import Perfil
    from app.routers import campanas as rc, frontend
    assert crear().status_code == 200
    s = {"correo": JEREMY, "perfil": "Dirección"}
    html = frontend._render_dashboard_html(JEREMY, "Jeremy", Perfil.DIRECCION, None, rc.para_pagina(s)).replace(" ", "")
    assert '"slug":"getnetonboarding"' in html and '"puede_crear":true' in html
    assert 'window.__campanas={"activo":false' not in html
    s2 = {"correo": "sup@example.com", "perfil": "Supervisor"}
    html2 = frontend._render_dashboard_html("sup@example.com", "Sup", Perfil.SUPERVISOR, None, rc.para_pagina(s2)).replace(" ", "")
    assert '"slug":"getnetonboarding"' in html2 and '"puede_crear":false' in html2
    sin = frontend._render_dashboard_html(JEREMY, "Jeremy", Perfil.DIRECCION).replace(" ", "")      # sin pasar campañas: queda apagado, no se rompe
    assert 'window.__campanas={"activo":false,"campanas":[],"puede_crear":false}' in sin


def test_el_lote_de_la_campana_cuenta_una_y_el_de_personal_cuenta_la_gente(base):
    assert crear().status_code == 200
    h = cl().get("/api/bitacora/historial").json()
    lotes = {l["modulo"]: l for l in (h["lotes"] if isinstance(h, dict) and "lotes" in h else h)}
    assert lotes["campana"]["resumen"]["cargadas"] == 1
    assert lotes["personal"]["resumen"]["cargadas"] == 4


def test_horas_flexibles_y_plantilla_con_validacion():
    """Excel suele dejar «09:00:00»: el dash lo acepta y lo guarda como HH:MM. La plantilla descargada trae validación de HH:MM en las 4 columnas de hora."""
    from app.campanas import validar as VC
    for crudo, esperado in [("09:00:00", "09:00"), ("9:00", "09:00"), (" 18:30:15 ", "18:30"), ("3:00 PM", "15:00"), ("9:00 a. m.", "09:00"), ("12:00 a. m.", "00:00"), ("", "")]:
        assert VC.hhmm_flex(crudo) == esperado, crudo
    for malo in ("25:00", "9:75", "nueve", "13:00 PM"):
        assert VC.hhmm_flex(malo) == malo                                        # no se inventa: la validación sigue avisando
    import io, openpyxl
    from app.campanas import plantilla
    wb = openpyxl.load_workbook(io.BytesIO(plantilla.generar({"posiciones": []})))
    custom = [d for d in wb["Personal"].data_validations.dataValidation if d.type == "custom"]
    assert sorted(str(d.sqref) for d in custom) == ["H2:H501", "I2:I501", "J2:J501", "K2:K501"]
    assert wb["Personal"]["H2"].number_format == "@"
    fila = {"emp": "91001", "pat": "Prueba", "nom": "Hora", "rol": "Agente", "ent": "09:00:00", "sal": "18:00:00", "ci": "14:00:00", "cf": "15:00:00"}
    res = VC.validar_personal([fila], VC.Contexto(dt.date(2026, 11, 9), {}, {}, campana={"posiciones": [], "multi": False}))
    assert res[0]["st"] == "ok" and res[0]["datos"]["ent"] == "09:00" and res[0]["datos"]["ci"] == "14:00", res[0]["er"]


def test_accesos_de_agentes_muestra_la_campana_de_cada_persona(base):
    """La pantalla de Accesos de agentes indica en qué campaña está cada cuenta: la dada de alta aquí, o Conekta si es de la campaña de siempre."""
    assert crear().status_code == 200
    cuentas.alta("200003", "Ana Lucía Soto", PW)
    cuentas.aprobar("200003", "dir@x.com")
    lista = cl().get("/api/guardia/admin/cuentas").json()["cuentas"]
    assert [(c["num"], c["campana"]) for c in lista] == [("200003", "Getnet Onboarding")]
    assert lista[0]["nombre"] == agentes.buscar("200003")["nombre"]          # se muestra el nombre de la plantilla (apellidos primero), para que el orden alfabético sea parejo
    assert cl("sup@example.com", "Supervisor").get("/api/guardia/admin/cuentas").status_code == 403      # solo Dirección


def test_accesos_las_acciones_tambien_devuelven_la_campana(base):
    assert crear().status_code == 200
    cuentas.alta("200003", "Ana Lucía Soto", PW)
    r = cl().post("/api/guardia/admin/aprobar", json={"num": "200003"}).json()
    assert r["cuentas"][0]["campana"] == "Getnet Onboarding" and r["cuentas"][0]["estado"] == "activa"


# ---------------------------------------------------------------- «Liderazgo y administración» (solo Dirección)
def test_lideres_una_vez_por_persona_y_solo_direccion(base):
    assert crear().status_code == 200
    segunda = {"nombre": "Global Payments", "cliente": "GP", "tipo": "CC", "inicio": "2026-10-01", "plantilla_contratada": "1"}
    filas2 = [dict(FILAS[0], _fila=2), {"_fila": 3, "emp": "300001", "pat": "Ruiz", "mat": "Mora", "nom": "Eva", "rol": "Agente", "ent": "09:00", "sal": "18:00"}]
    assert crear(campana=segunda, filas=filas2).status_code == 200                      # Daniel Rivera (200001) también supervisa la segunda campaña
    r = cl().get("/api/campanas/lideres")
    assert r.status_code == 200
    lis = {x["emp"]: x for x in r.json()["lideres"]}
    assert set(lis) == {"200001", "200002"}                                              # los agentes no son «Liderazgo»
    assert sorted(c["slug"] for c in lis["200001"]["campanas"]) == ["getnetonboarding", "globalpayments"] and lis["200001"]["ent"] == "09:00"
    assert lis["200001"]["mail"] == "daniel.rivera@grupocsi.com" and "conexion" in lis["200001"]
    sup = cl("sup@example.com", "Supervisor")
    assert sup.get("/api/campanas/lideres").status_code == 200                           # 19.0.3: el supervisor la ve, pero solo lo mínimo (sin correos ni conexión)
    assert all("mail" not in x and "conexion" not in x for x in sup.get("/api/campanas/lideres").json()["lideres"])
    assert cl().get("/api/campanas").json()["lider"] is True and sup.get("/api/campanas").json()["lider"] is False and sup.get("/api/campanas").json()["lider_vista"] is True


def test_asistencia_de_lideres_solo_direccion_y_con_sus_numeros(base):
    from app.checadas import mapping, sync
    assert "lider" in sync.campanas()                                                     # Liderazgo existe aunque aún no haya campañas nuevas (Conekta y altas manuales)
    assert crear().status_code == 200
    assert "lider" in sync.campanas()
    assert set(mapping.nums_de("lider")) == {"200001", "200002"}
    assert "200001" not in mapping.nums_de("getnetonboarding")                           # el líder no se cuenta como agente de la campaña
    assert cl().get("/api/asistencia/lider").status_code == 200
    assert cl("sup@example.com", "Supervisor").get("/api/asistencia/lider").status_code == 200       # 19.0.3: la ve el supervisor (solo lectura)
    assert cl("sup@example.com", "Supervisor").get("/api/checadas/lider").status_code == 200
    assert cl("sup@example.com", "Supervisor").post("/api/checadas/lider/autorizar", json={}).status_code == 403
    assert cl("sup@example.com", "Supervisor").get("/api/asistencia/getnetonboarding").status_code == 200      # lo demás no cambia


# ---------------------------------------------------------------- Liderazgo y administración: altas manuales y el supervisor de Conekta
MARIANA = {"emp": "300001", "pat": "Ruiz", "mat": "Ramírez", "nom": "Mariana", "rol": "team_leader", "mail": "mariana.ruiz@grupocsi.com", "ent": "09:00", "sal": "18:00"}
ADMIN = {"emp": "300002", "pat": "López", "mat": "Díaz", "nom": "Sofía", "rol": "administrativo", "puesto": "Analista de RH", "ent": "09:00", "sal": "18:00"}


def _lids(c=None):
    return (c or cl()).get("/api/campanas/lideres").json()


def test_alta_manual_en_liderazgo_sin_campana(base):
    assert [p["emp"] for p in _lids()["lideres"]] == []
    r = cl().post("/api/campanas/lideres/alta", json=MARIANA)
    assert r.status_code == 200, r.text
    assert cl().post("/api/campanas/lideres/alta", json=ADMIN).status_code == 200
    ls = {p["emp"]: p for p in _lids()["lideres"]}
    assert set(ls) == {"300001", "300002"}
    m, a = ls["300001"], ls["300002"]
    assert m["rol"] == "team_leader" and m["origen"] == "manual" and m["campanas"] == [] and m["mail"] == "mariana.ruiz@grupocsi.com"
    assert a["rol"] == "administrativo" and a["puesto"] == "Analista de RH" and not a.get("mail")
    assert m["dn"] == "Mariana Ruiz Ramírez" and m["cn"] == "Ruiz Ramírez Mariana"
    from app.checadas import mapping
    assert set(mapping.nums_de("lider")) == {"300001", "300002"}                           # checan en el biométrico como cualquier líder


def test_alta_manual_validaciones_y_permisos(base):
    assert cl("sup@example.com", "Supervisor").post("/api/campanas/lideres/alta", json=MARIANA).status_code == 403
    assert cl("sup@example.com", "Supervisor").get("/api/campanas/lideres").status_code == 200       # lectura mínima (19.0.3); alta solo Dirección
    assert cl().post("/api/campanas/lideres/alta", json=dict(MARIANA, rol="agente")).status_code == 409            # los agentes van en su campaña
    assert cl().post("/api/campanas/lideres/alta", json=dict(MARIANA, mail="")).status_code == 409               # TL y supervisor necesitan correo
    assert cl().post("/api/campanas/lideres/alta", json=dict(MARIANA, emp="12")).status_code == 409
    assert cl().post("/api/campanas/lideres/alta", json=dict(MARIANA, ent="18:00", sal="09:00")).status_code == 409
    assert cl().post("/api/campanas/lideres/alta", json=MARIANA).status_code == 200
    assert cl().post("/api/campanas/lideres/alta", json=MARIANA).status_code == 409                               # ya existe
    assert cl().post("/api/campanas/lideres/alta", json=dict(ADMIN, emp="300009", mail="mariana.ruiz@grupocsi.com")).status_code == 409   # correo ajeno
    assert crear().status_code == 200
    r = cl().post("/api/campanas/lideres/alta", json=dict(MARIANA, emp="200001", mail="otra@grupocsi.com"))       # ya aparece por su campaña
    assert r.status_code == 409 and "ya aparece" in r.text
    assert cl().post("/api/campanas/lideres/alta", json=dict(MARIANA, emp="200003", mail="otra@grupocsi.com")).status_code == 409   # es agente de Getnet
    # una campaña nueva tampoco puede repetir el número de una persona de Liderazgo
    r = cl().post("/api/campanas/revisar", json={"modo": "personal", "slug": "getnetonboarding", "filas": [dict(AGENTE, emp="300001")]})
    assert r.json()["filas"][0]["st"] == "error"


def test_baja_y_reactivar_persona_de_liderazgo(base):
    cl().post("/api/campanas/lideres/alta", json=MARIANA); cl().post("/api/campanas/lideres/alta", json=ADMIN)
    r = cl().post("/api/campanas/lideres/baja", json={"emp": "300002", "fecha": dt.date.today().isoformat(), "motivo": "Renuncia voluntaria"})
    assert r.status_code == 200, r.text
    j = _lids()
    assert [p["emp"] for p in j["lideres"]] == ["300001"] and [p["emp"] for p in j["bajas"]] == ["300002"]
    assert j["bajas"][0]["baja"]["motivo"] == "Renuncia voluntaria"
    from app.checadas import mapping
    assert set(mapping.nums_de("lider")) == {"300001"}                                                              # la baja deja de aparecer en Asistencia
    assert cl().post("/api/campanas/lideres/baja", json={"emp": "300002", "fecha": dt.date.today().isoformat(), "motivo": "x"}).status_code == 404
    assert cl().post("/api/campanas/lideres/baja", json={"emp": "300001", "fecha": "", "motivo": "x"}).status_code == 409
    assert cl("sup@example.com", "Supervisor").post("/api/campanas/lideres/reactivar", json={"emp": "300002"}).status_code == 403
    assert cl().post("/api/campanas/lideres/reactivar", json={"emp": "300002"}).status_code == 200
    j = _lids()
    assert sorted(p["emp"] for p in j["lideres"]) == ["300001", "300002"] and j["bajas"] == []
    assert cl().post("/api/campanas/lideres/reactivar", json={"emp": "300002"}).status_code == 404


def test_supervisor_de_conekta_aparece_en_liderazgo(base, monkeypatch, tmp_path):
    p = tmp_path / "period_data.json"
    p.write_text(json.dumps({"agentes_numeros": [
        {"num": "88514", "nombre": "Rodrigo Israel Contreras Bazán", "activo": True},
        {"num": "84356", "nombre": "Ramses Rangel Sánchez", "activo": True},
        {"num": "44591", "nombre": "Alejandro Muñoz Zuñiga", "activo": True}],
        "agentes_horarios": [{"nombre": "Rodrigo Israel Contreras Bazán", "entrada": "09:00", "salida": "18:00"}]}), encoding="utf-8")
    monkeypatch.setenv("PERIOD_DATA_PATH", str(p))
    agentes.refrescar  # (la hoja se lee de period_data.json)
    ls = {x["emp"]: x for x in _lids()["lideres"]}
    assert "88514" in ls and ls["88514"]["rol"] == "supervisor" and ls["88514"]["origen"] == "conekta"
    assert ls["88514"]["campanas"] == [{"slug": "conekta", "nombre": "Conekta", "rol": "supervisor"}]
    assert ls["88514"]["cn"] == "Contreras Bazán Rodrigo Israel" and ls["88514"]["mail"] == "rodrigo.contreras@grupocsi.com"
    assert (ls["88514"]["ent"], ls["88514"]["sal"]) == ("09:00", "18:00")
    assert "44591" not in ls                                                                                      # un agente no es líder
    from app.checadas import mapping
    assert "88514" in mapping.nums_de("lider") and "88514" not in mapping.nums_de("conekta")
    # Ramsés (líder de proyecto) se puede añadir a mano aunque esté en la hoja de Conekta: no es agente
    r = cl().post("/api/campanas/lideres/alta", json={"emp": "84356", "pat": "Rangel", "mat": "Sánchez", "nom": "Ramses", "rol": "administrativo", "puesto": "Líder de proyecto", "ent": "09:00", "sal": "18:00"})
    assert r.status_code == 200, r.text
    # un agente de Conekta no
    assert cl().post("/api/campanas/lideres/alta", json=dict(MARIANA, emp="44591", mail="otro@grupocsi.com")).status_code == 409
    # Rodrigo ya aparece solo: no se puede duplicar a mano
    assert cl().post("/api/campanas/lideres/alta", json=dict(MARIANA, emp="88514", mail="rodrigo@grupocsi.com")).status_code == 409
