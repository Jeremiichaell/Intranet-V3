"""Parche 18.28: saldo de vacaciones (archivo de Recursos Humanos), Home office programado por el supervisor y la comida de Getnet con el equipo bloqueado."""
import datetime as dt
import io
import json
import os
import shutil

import openpyxl
import pytest

from app.asistencia import home, saldos, store, vacaciones
from app.notify import mailer
from test_asistencia import client  # noqa: F401
from test_auxiliares import activa, agente_http, avanza, pasa, reloj, _inicia, _sup, D0, NUM  # noqa: F401
from test_guardia import entorno, http  # noqa: F401  (entorno: fixture autouse)

NOMBRE = "Ana María Pérez López"
HOY = dt.date.today()


@pytest.fixture(autouse=True)
def mundo(monkeypatch, entorno):
    monkeypatch.setattr(store, "VAC_ANTICIPACION_DIAS", 14)
    d = store.data_dir()
    for n in os.listdir(d):
        q = os.path.join(d, n)
        shutil.rmtree(q) if os.path.isdir(q) else os.unlink(q)
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, html=None: (True, "ok"))
    pd = os.environ["PERIOD_DATA_PATH"]
    with open(pd, "w", encoding="utf-8") as f:
        json.dump({"periods": {}, "agentes_numeros": [{"num": NUM, "nombre": NOMBRE, "activo": True}, {"num": "44591", "nombre": "Luis Gómez Ruiz", "activo": True}],
                   "agentes_horarios": [{"num": NUM, "nombre": NOMBRE, "entrada": "09:00", "salida": "18:00"},
                                        {"num": "44591", "nombre": "Luis Gómez Ruiz", "entrada": "13:00", "salida": "22:00"}]}, f)
    yield


def iso(n):
    return (HOY + dt.timedelta(days=n)).isoformat()


def lunes(desde=20):
    """El primer lunes a `desde` días de hoy o después."""
    d = HOY + dt.timedelta(days=desde)
    return d + dt.timedelta(days=(7 - d.weekday()) % 7)


def xlsx(filas, bajas=()):
    """El archivo con el formato del de Recursos Humanos: renglón de título, encabezados, personas y una hoja de bajas sin encabezado."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "INOVITZ"
    ws.append(["INOVITZ"])
    ws.append(["NÚMERO DE EMPLEADO", "NOMBRE", "INGRESO/ANIVERSARIO", "ANTIGÜEDAD REAL", "ANTIGÜEDAD", "DIAS ACUMULADOS POR SU ANIVERSARIO, ESTOS VARIAN DEPENDIENDO DE LA ANTIGÜEDAD ",
               "TOTAL DE DÍAS DISPONIBLES A LA FECHA DE HOY ", None, "ANIVERSARIOS"])
    for num, nombre, anual, total in filas:
        ws.append([num, nombre, dt.datetime(2022, 1, 11), "x", "y", anual, total])
    wb2 = wb.create_sheet("BAJAS INOVITZ")
    for num, nombre in bajas:
        wb2.append([num, nombre, dt.datetime(2024, 1, 1), "x", "y", 14, 3])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def carga(total=10, num=NUM, nombre="PEREZ LOPEZ ANA MARIA", corte=None):
    return saldos.importar(xlsx([(num, nombre, 14, total)]), "VACACIONES_INO.xlsx", "jeremy@x.com", corte=corte or HOY)


# ================================================================== el archivo de Recursos Humanos
def test_el_archivo_se_lee_con_su_formato_y_se_omiten_las_bajas():
    r = saldos.leer_xlsx(xlsx([(84356, "RANGEL SANCHEZ RAMSES", 24, 34), ("90304", "RESENDIZ NAVA JEREMY MICHAEL", 14, 20), (90378, "ROJAS MARTINEZ HUGO EDGAR", 0, 0)], bajas=[(90386, "ZEPEDA TOVAR ANA LUCY")]))
    assert set(r["emps"]) == {"84356", "90304", "90378"} and r["bajas_omitidas"] == 1
    assert r["emps"]["84356"]["total"] == 34 and r["emps"]["84356"]["anual"] == 24 and r["emps"]["84356"]["nombre"] == "RANGEL SANCHEZ RAMSES"


def test_un_archivo_que_no_es_el_de_vacaciones_se_rechaza_con_un_mensaje():
    with pytest.raises(ValueError) as e:
        saldos.leer_xlsx(b"esto no es un excel")
    assert "Excel" in str(e.value)
    wb = openpyxl.Workbook()
    wb.active.append(["a", "b"])
    b = io.BytesIO()
    wb.save(b)
    with pytest.raises(ValueError) as e:
        saldos.leer_xlsx(b.getvalue())
    assert "TOTAL DE DÍAS DISPONIBLES" in str(e.value)


def test_el_numero_repetido_se_queda_con_el_primero_y_avisa():
    r = saldos.leer_xlsx(xlsx([(90311, "MONTIEL TORAL MARIA", 14, 7), (90311, "MONROY IZOZORBE SANDRA", 12, 0)]))
    assert r["emps"]["90311"]["total"] == 7 and "dos veces" in r["avisos"][0]


@pytest.mark.skipif(not os.path.exists(saldos.SEMILLA), reason="la semilla con datos de personal no viaja en el repositorio")
def test_la_semilla_del_parche_trae_a_los_de_recursos_humanos(monkeypatch):
    monkeypatch.delenv("VACACIONES_SALDOS_SEMILLA", raising=False)
    s = saldos.cargar()
    assert s["corte"] == "2026-11-24" and s["emps"]["84356"]["total"] == 34 and s["emps"]["89489"]["total"] == 1
    assert "90386" not in s["emps"]                                                  # una baja no tiene saldo


# ================================================================== el saldo y la regla de pedir
def test_el_saldo_descuenta_lo_capturado_despues_del_corte_sin_sabados_ni_domingos():
    carga(10)
    assert saldos.saldo("conekta", NUM, NOMBRE, pendientes=0)["disponibles"] == 10
    d0 = lunes(20)
    store.apply_incidencia("conekta", "sup", [NOMBRE], d0.isoformat(), (d0 + dt.timedelta(days=6)).isoformat(), "V")             # lunes a domingo
    s = saldos.saldo("conekta", NUM, NOMBRE, pendientes=0)
    assert s["usados"] == 5 and s["disponibles"] == 5


def test_lo_capturado_antes_del_corte_no_se_vuelve_a_descontar():
    carga(10, corte=HOY + dt.timedelta(days=40))
    d0 = lunes(20)
    store.apply_incidencia("conekta", "sup", [NOMBRE], d0.isoformat(), (d0 + dt.timedelta(days=2)).isoformat(), "V")
    assert saldos.saldo("conekta", NUM, NOMBRE, pendientes=0)["disponibles"] == 10


def test_pedir_mas_dias_de_los_que_le_quedan_se_bloquea_y_dice_cuantos():
    carga(2)
    d0 = lunes(20)
    with pytest.raises(ValueError) as e:
        vacaciones.solicitar("conekta", NUM, NOMBRE, d0.isoformat(), (d0 + dt.timedelta(days=2)).isoformat())           # lunes a miércoles = 3 días
    m = str(e.value)
    assert "pide 3 días" in m and "solo te quedan 2" in m and "sábados y domingos" in m
    it = vacaciones.solicitar("conekta", NUM, NOMBRE, d0.isoformat(), (d0 + dt.timedelta(days=1)).isoformat())          # 2 días sí alcanzan
    assert it["estado"] == "pendiente"


def test_un_fin_de_semana_no_gasta_dias_y_los_pendientes_apartan_dias():
    carga(3)
    d0 = lunes(20)
    vacaciones.solicitar("conekta", NUM, NOMBRE, (d0 - dt.timedelta(days=2)).isoformat(), (d0 - dt.timedelta(days=1)).isoformat())      # sábado y domingo: 0 días
    assert saldos.saldo("conekta", NUM, NOMBRE)["libres"] == 3
    vacaciones.solicitar("conekta", NUM, NOMBRE, d0.isoformat(), (d0 + dt.timedelta(days=1)).isoformat())                              # 2 días
    s = saldos.saldo("conekta", NUM, NOMBRE)
    assert s["disponibles"] == 3 and s["pendientes"] == 2 and s["libres"] == 1
    otra = lunes(40)
    with pytest.raises(ValueError) as e:
        vacaciones.solicitar("conekta", NUM, NOMBRE, otra.isoformat(), (otra + dt.timedelta(days=1)).isoformat())
    assert "solo te quedan 1" in str(e.value) and "pendientes" in str(e.value)


def test_sin_dias_no_puede_pedir_ninguno():
    carga(0)
    with pytest.raises(ValueError) as e:
        vacaciones.solicitar("conekta", NUM, NOMBRE, lunes(20).isoformat(), lunes(20).isoformat())
    assert str(e.value).startswith("Ya no tienes días de vacaciones disponibles")


def test_quien_no_esta_en_el_archivo_no_se_bloquea():
    carga(0, num="90999", nombre="OTRA PERSONA")
    assert vacaciones.solicitar("conekta", NUM, NOMBRE, lunes(20).isoformat(), lunes(20).isoformat())["estado"] == "pendiente"
    assert saldos.saldo("conekta", NUM, NOMBRE) is None


def test_se_encuentra_por_nombre_si_el_numero_no_coincide():
    carga(4, num="11111", nombre="PEREZ LOPEZ ANA MARIA")                              # apellidos primero, como en el archivo
    s = saldos.saldo("conekta", "88514", NOMBRE, pendientes=0)
    assert s and s["total"] == 4


def test_al_autorizar_se_vuelve_a_revisar_el_saldo():
    carga(3)
    d0 = lunes(20)
    it = vacaciones.solicitar("conekta", NUM, NOMBRE, d0.isoformat(), (d0 + dt.timedelta(days=2)).isoformat())          # 3 días: justo
    d1 = lunes(40)
    store.apply_incidencia("conekta", "sup", [NOMBRE], d1.isoformat(), d1.isoformat(), "V")                              # el supervisor le captura 1 día aparte
    with pytest.raises(ValueError) as e:
        vacaciones.autorizar("conekta", it["id"], "r@x.com", "Rodrigo")
    assert "No se puede autorizar" in str(e.value) and "solo le quedan 2" in str(e.value)
    assert vacaciones.listar("conekta")[0]["estado"] == "pendiente"                                                      # no se pierde: el supervisor la rechaza o el agente la cambia


def test_autorizar_con_saldo_suficiente_descuenta_y_deja_los_dias_en_v():
    carga(3)
    d0 = lunes(20)
    it = vacaciones.solicitar("conekta", NUM, NOMBRE, d0.isoformat(), (d0 + dt.timedelta(days=2)).isoformat())
    vacaciones.autorizar("conekta", it["id"], "r@x.com", "Rodrigo")
    s = saldos.saldo("conekta", NUM, NOMBRE)
    assert s["disponibles"] == 0 and s["pendientes"] == 0 and s["libres"] == 0


# ================================================================== API
def _agente():
    activa()
    return agente_http()


def test_el_agente_ve_su_saldo_en_su_record_y_en_sus_solicitudes():
    carga(8)
    c = _agente()
    v = c.get("/api/agente/vacaciones").json()
    assert v["saldo"]["disponibles"] == 8 and v["saldo"]["libres"] == 8 and v["saldo"]["total"] == 8
    r = c.get("/api/agente/registro").json()
    assert r["vac_saldo"]["libres"] == 8
    d0 = lunes(20)
    ok = c.post("/api/agente/vacaciones", json={"desde": d0.isoformat(), "hasta": (d0 + dt.timedelta(days=2)).isoformat()}).json()
    assert ok["saldo"]["libres"] == 5 and ok["saldo"]["pendientes"] == 3 and "num" not in ok["solicitudes"][0]
    d1 = lunes(40)
    mal = c.post("/api/agente/vacaciones", json={"desde": d1.isoformat(), "hasta": (d1 + dt.timedelta(days=6)).isoformat()})
    assert mal.status_code == 200                                                    # 5 días hábiles caben en los 5 que quedan
    mal = c.post("/api/agente/vacaciones", json={"desde": lunes(60).isoformat(), "hasta": lunes(60).isoformat()})
    assert mal.status_code == 400 and "Ya no tienes días" in mal.json()["detail"]


def test_el_agente_sin_registro_en_el_archivo_no_ve_saldo():
    c = _agente()
    assert c.get("/api/agente/vacaciones").json()["saldo"] is None
    assert c.get("/api/agente/registro").json()["vac_saldo"] is None


def test_el_supervisor_ve_el_saldo_de_quien_pide_y_en_su_tabla():
    carga(8)
    c = _agente()
    d0 = lunes(20)
    c.post("/api/agente/vacaciones", json={"desde": d0.isoformat(), "hasta": (d0 + dt.timedelta(days=1)).isoformat()})
    sup = client("Supervisor")
    p = sup.get("/api/vacaciones/avisos").json()["campanas"][0]["pendientes"][0]
    assert p["saldo"] == {"disponibles": 8, "pide": 2, "total": 8}
    pv = sup.get(f"/api/vacaciones/conekta/{p['id']}/previa").json()
    assert pv["saldo"]["disponibles"] == 8 and pv["saldo"]["pide"] == 2
    t = sup.get("/api/vacaciones/saldos/conekta").json()
    assert t["corte"] == HOY.isoformat() and [(x["num"], x["disponibles"]) for x in t["saldos"]] == [(NUM, 8)]
    assert c.get("/api/vacaciones/saldos/conekta").status_code == 403                  # el agente no ve la tabla del equipo
    assert sup.post(f"/api/vacaciones/conekta/{p['id']}/autorizar").status_code == 200
    assert sup.get("/api/vacaciones/saldos/conekta").json()["saldos"][0]["disponibles"] == 6


def test_direccion_carga_el_archivo_y_nadie_mas():
    raw = xlsx([(NUM, "PEREZ LOPEZ ANA MARIA", 14, 9), ("44591", "GOMEZ RUIZ LUIS", 14, 0)], bajas=[(90386, "BAJA PERSONA")])
    f = {"archivo": ("VACACIONES_INO.xlsx", raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    assert client("Supervisor").post("/api/vacaciones/saldos", files=f).status_code == 403
    assert http().post("/api/vacaciones/saldos", files=f).status_code == 401
    d = client("Dirección", "dir@example.com")
    assert d.get("/api/vacaciones/saldos").json()["cargado"] is False
    r = d.post("/api/vacaciones/saldos", files=f)
    assert r.status_code == 200
    j = r.json()
    assert j["empleados"] == 2 and j["bajas_omitidas"] == 1 and j["corte"] == HOY.isoformat() and j["por_num"][NUM]["disponibles"] == 9 and j["por_num"]["44591"]["total"] == 0 and j["sin_dias"] == 1
    assert d.get("/api/vacaciones/saldos").json()["cargado"] is True
    assert client("Supervisor").get("/api/vacaciones/saldos").status_code == 403
    mal = d.post("/api/vacaciones/saldos", files={"archivo": ("x.xlsx", b"nada", "application/octet-stream")})
    assert mal.status_code == 400 and "Excel" in mal.json()["detail"]


# ================================================================== Home office programado
@pytest.fixture
def regla(monkeypatch):
    monkeypatch.setenv("AUXILIARES_HOME_PROGRAMADO", "1")
    monkeypatch.setattr(home, "hoy_local", lambda: D0.date())          # el reloj de las pruebas de Auxiliares es el 3-nov-2026


def _prog(c, nombres=(NOMBRE,), desde="2026-11-03", hasta=None, quitar=False):
    return c.post("/api/asistencia/conekta/home", json={"agentes": list(nombres), "desde": desde, "hasta": hasta or desde, "quitar": quitar})


def test_el_supervisor_programa_y_quita_home_office(regla):
    sup = client("Supervisor")
    r = _prog(sup, desde="2026-11-04", hasta="2026-11-06")
    assert r.status_code == 200 and r.json()["cambios"] == 3 and sorted(r.json()["dias"]) == ["2026-11-04", "2026-11-05", "2026-11-06"]
    assert r.json()["dias"]["2026-11-05"][0] == {"num": NUM, "nombre": NOMBRE, "por": "sup@example.com"}
    assert _prog(sup, desde="2026-11-04", hasta="2026-11-06").json()["cambios"] == 0                       # ya estaba así
    assert home.programado("conekta", NUM, "2026-11-05") and not home.programado("conekta", "44591", "2026-11-05")
    q = _prog(sup, desde="2026-11-05", quitar=True)
    assert q.json()["cambios"] == 1 and sorted(sup.get("/api/asistencia/conekta/home").json()["dias"]) == ["2026-11-04", "2026-11-06"]


def test_solo_supervisor_o_direccion_programan_y_con_datos_validos(regla):
    assert http().post("/api/asistencia/conekta/home", json={"agentes": [NOMBRE], "desde": "2026-11-04"}).status_code == 401
    c = _agente()
    assert c.post("/api/asistencia/conekta/home", json={"agentes": [NOMBRE], "desde": "2026-11-04"}).status_code in (401, 403)
    sup = client("Supervisor")
    assert _prog(sup, desde="2026-11-02").status_code == 400                                               # el pasado no se programa
    assert _prog(sup, desde="2026-11-05", hasta="2026-11-04").status_code == 400
    assert _prog(sup, desde="2026-11-04", hasta="2027-02-01").status_code == 400                           # más de 31 días
    m = _prog(sup, nombres=["Persona Que No Existe"], desde="2026-11-04")
    assert m.status_code == 400 and "No. de empleado" in m.json()["detail"]
    assert _prog(client("Dirección", "dir@example.com"), desde="2026-11-04").status_code == 200


def test_sin_programar_el_agente_no_puede_entrar_en_home_y_programado_si(regla, reloj):
    activa(); c = agente_http()
    r = c.post("/api/auxiliares/iniciar", json={"modo": "home"})
    assert r.status_code == 409 and "no tienes Home office programado" in r.json()["detail"] and "biométrico" in r.json()["detail"]
    y = c.get("/api/auxiliares/yo").json()
    assert y["home_prog"] == {"activa": True, "hoy": False, "proximos": []}
    _prog(client("Supervisor"), desde="2026-11-04")                                                          # mañana
    y = c.get("/api/auxiliares/yo").json()
    assert y["home_prog"]["hoy"] is False and y["home_prog"]["proximos"] == ["2026-11-04"]
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home"}).status_code == 409                      # mañana no es hoy
    _prog(client("Supervisor"), desde="2026-11-03")
    assert c.get("/api/auxiliares/yo").json()["home_prog"]["hoy"] is True
    r = c.post("/api/auxiliares/iniciar", json={"modo": "home"})
    assert r.status_code == 200 and r.json()["mod"] == "home"


def test_programado_para_hoy_no_se_entra_como_site_sin_checada(regla, reloj):
    activa(); c = agente_http()
    _prog(client("Supervisor"), desde="2026-11-03")
    r = c.post("/api/auxiliares/iniciar", json={"modo": "ofi"})
    assert r.status_code == 409 and "programó Home office" in r.json()["detail"]


def test_quien_ya_inicio_hoy_no_se_bloquea_al_retomar(regla, reloj):
    activa(); c = agente_http()
    q = client("Supervisor")
    _prog(q, desde="2026-11-03")
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home"}).status_code == 200
    _prog(q, desde="2026-11-03", quitar=True)                                                                 # el supervisor se arrepiente con la jornada abierta
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home"}).status_code == 200                      # retomar la jornada de hoy sigue valiendo


def test_la_regla_se_apaga_con_la_variable(monkeypatch, reloj):
    monkeypatch.setenv("AUXILIARES_HOME_PROGRAMADO", "0")
    activa(); c = agente_http()
    assert c.get("/api/auxiliares/yo").json()["home_prog"]["activa"] is False
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home"}).status_code == 200


def test_site_sigue_pidiendo_su_checada_y_no_pide_programacion(regla, reloj):
    activa(); c = agente_http()
    r = c.post("/api/auxiliares/iniciar", json={"modo": "ofi"})
    assert r.status_code == 409 and "checada" in r.json()["detail"]                                           # no programado: Site con checada


def test_el_home_programado_se_guarda_por_campana_y_lo_pasado_se_limpia(regla):
    home.programar("conekta", "s", [NOMBRE], "2026-11-03", "2026-11-04", False, None, {NUM: {"nombre": NOMBRE, "tu": "09:00–18:00"}}, hoy=dt.date(2026, 11, 3))
    assert home.lista("conekta", hoy=dt.date(2026, 11, 3))["dias"].keys() == {"2026-11-03", "2026-11-04"}
    home.programar("conekta", "s", [NOMBRE], "2026-11-10", None, False, None, {NUM: {"nombre": NOMBRE, "tu": "09:00–18:00"}}, hoy=dt.date(2026, 11, 5))
    assert sorted(home.lista("conekta", hoy=dt.date(2026, 11, 5))["dias"]) == ["2026-11-10"]               # lo de antes de hoy ya no se guarda
    assert home.lista("otra", hoy=dt.date(2026, 11, 5))["dias"] == {}


# ================================================================== Getnet: comida con el equipo bloqueado
def test_comida_de_getnet_con_el_equipo_bloqueado_una_hora_cuenta_completa(reloj):
    """Reporte de Getnet: marcan Comida, bloquean la laptop y al regresar solo salía 1 minuto. La hora sin latidos cuenta entera y la comida queda usada."""
    activa(); c = agente_http(); _inicia(c)
    pasa(reloj, c, 120)
    c.post("/api/auxiliares/estado", json={"estado": "com"})
    pasa(reloj, c, 1)                                                              # un latido y bloquea
    avanza(reloj, minutes=60)                                                      # una hora sin ninguna señal
    r = c.post("/api/auxiliares/estado", json={"estado": "on"}).json()
    com = [g for g in r["segs"] if g["s"] == "com"]
    assert len(com) == 1 and round(com[0]["b"] - com[0]["a"]) == 61                # no se partió en 1 minuto + hueco
    assert r["comida_usada"] is True and r["estado"] == "on"


# ================================================================== renombre: lo capturado con el nombre viejo pasa al nuevo
def test_al_renombrar_a_alguien_lo_capturado_pasa_a_su_nombre_nuevo():
    viejo, nuevo = "García Sicardo María Fernanda", "García Sicardo Kenia Nirvana"
    store.apply_incidencia("conekta", "sup", [viejo], "2026-11-16", "2026-11-16", "D")
    store.apply_incidencia("conekta", "sup", [viejo], "2026-11-17", "2026-11-17", "VU", motivo="Trámite")
    store.apply_incidencia("conekta", "sup", [nuevo], "2026-11-18", "2026-11-18", "V", hoy=dt.date(2026, 11, 1))
    store.apply_incidencia("conekta", "sup", [nuevo], "2026-11-16", "2026-11-16", "FJ")                      # la misma fecha en los dos: gana el nombre nuevo
    assert store.fusionar_nombres("conekta", [(viejo, nuevo, "89489")], "t") == 1
    ags = store.load("conekta")["agents"]
    assert [a["name"] for a in ags] == [nuevo]
    a = ags[0]
    assert a["days"] == {"2026-11-16": "FJ", "2026-11-17": "VU", "2026-11-18": "V"} and a["notes"]["2026-11-17"] == "Trámite" and a["num"] == "89489"
    assert store.fusionar_nombres("conekta", [(viejo, nuevo, "89489")], "t") == 0                            # ya está: no se vuelve a guardar
    assert store.fusionar_nombres("conekta", [("Nadie Aqui", nuevo, "1")], "t") == 0


def test_un_renombre_sin_nada_capturado_no_crea_renglones():
    assert store.fusionar_nombres("conekta", [("A B", "C D", "1")], "t") == 0
    assert store.load("conekta") is None
