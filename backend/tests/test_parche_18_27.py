"""Parche 18.27: el récord de asistencia del agente cuadra con el checador (checada de hoy), Site exige checada en toda campaña sincronizada, Reactivar de agentes,
Headcount y En vivo en Liderazgo y administración."""
import datetime as dt

from app.asistencia import registro

NUM = "90391"
NOMBRE = "Jorge Francisco Sanchez Velazquez"


def _cods(cache, hoy=dt.date(2026, 11, 23), ahora_min=10 * 60 + 30, desde="2026-11-23", hasta="2026-11-23"):
    hor = {"ent": 540, "sal": 1080, "hist": []}
    return registro.codigos("contracargos", NUM, NOMBRE, desde, hasta, hoy=hoy, ahora_min=ahora_min, cache=cache, ds={"agents": []}, hor=hor)


def test_checada_de_hoy_que_aun_no_esta_en_el_calculo_oficial_cuenta_como_asistencia():
    # Jorge Francisco checó 9:07 y el cálculo oficial todavía no trae el día: antes salía «falta» pasada la hora 10:00
    cache = {"days": {}, "hoy": {"fecha": "2026-11-23", "last_id": 9, "p": {NUM: [9 * 60 + 7]}}}
    c = _cods(cache)
    assert c["2026-11-23"]["c"] == "A" and c["2026-11-23"]["e"] == 9 * 60 + 7


def test_checada_de_hoy_tarde_es_retardo_y_sin_checada_sigue_siendo_falta():
    c = _cods({"days": {}, "hoy": {"fecha": "2026-11-23", "p": {NUM: [9 * 60 + 40]}}})
    assert c["2026-11-23"]["c"] == "R"
    c = _cods({"days": {"90999": {"2026-11-20": {"e": 540, "i": []}}}, "hoy": {"fecha": "2026-11-23", "p": {}}})
    assert "2026-11-23" not in c                                   # sin ninguna checada de la persona no se adivina nada
    c = _cods({"days": {NUM: {"2026-11-20": {"e": 540, "i": []}}}, "hoy": {"fecha": "2026-11-23", "p": {}}})
    assert c["2026-11-23"]["c"] == "FI"                            # ya checó otros días y hoy van más de 60 minutos sin checada


def test_checada_de_hoy_de_otra_persona_no_se_le_pega():
    cache = {"days": {NUM: {"2026-11-20": {"e": 540, "i": []}}}, "hoy": {"fecha": "2026-11-23", "p": {"11111": [540]}}}
    assert _cods(cache)["2026-11-23"]["c"] == "FI"


def test_checada_de_un_dia_que_no_es_hoy_en_hoy_no_cuenta():
    cache = {"days": {NUM: {"2026-11-20": {"e": 540, "i": []}}}, "hoy": {"fecha": "2026-11-22", "p": {NUM: [540]}}}
    assert _cods(cache)["2026-11-23"]["c"] == "FI"


def test_site_exige_checada_en_las_campanas_nuevas(monkeypatch):
    from app.auxiliares import store as astore
    from app.checadas import sync
    monkeypatch.setattr(astore, "campana_de", lambda num: "contracargos")
    monkeypatch.setattr(sync, "campanas", lambda: ["conekta", "contracargos"])
    monkeypatch.setenv("AUXILIARES_SITE_EXIGE_CHECADA", "1")
    assert astore.exige_checada("90391") is True
    monkeypatch.setattr(sync, "campanas", lambda: ["conekta"])
    assert astore.exige_checada("90391") is False                  # una campaña que no se sincroniza no se bloquea
    monkeypatch.setenv("AUXILIARES_SITE_EXIGE_CHECADA", "0")
    monkeypatch.setattr(sync, "campanas", lambda: ["conekta", "contracargos"])
    assert astore.exige_checada("90391") is False                  # el interruptor sigue apagando todo


# ================================================================== Reactivar a un agente de una campaña (caso Angel Gael)
from tests.test_campanas import base, cl, crear  # noqa: E402,F401
from tests.test_guardia import entorno  # noqa: E402,F401  (fixture autouse)

HOYS = dt.date.today().isoformat()


def _eq(c, slug="getnetonboarding"):
    return {p["emp"]: p for p in c.get("/api/campanas/%s/personal" % slug).json()["personal"]}


def test_reactivar_agente_de_una_campana_vuelve_con_sus_datos(base):
    assert crear().status_code == 200
    c = cl()
    antes = _eq(c)["200003"]
    assert antes["rol"] == "agente" and not antes.get("baja")
    r = c.post("/api/campanas/getnetonboarding/baja", json={"emp": "200003", "fecha": HOYS, "motivo": "Renuncia voluntaria"})
    assert r.status_code == 200, r.text
    assert _eq(c)["200003"]["baja"]["motivo"] == "Renuncia voluntaria"
    r = c.post("/api/campanas/getnetonboarding/reactivar", json={"emp": "200003"})
    assert r.status_code == 200 and r.json()["lotes"] >= 1, r.text
    d = _eq(c)["200003"]
    assert not d.get("baja") and (d["ent"], d["sal"], d["ci"], d["cf"]) == (antes["ent"], antes["sal"], antes["ci"], antes["cf"])


def test_reactivar_pide_permiso_y_baja_existente(base):
    assert crear().status_code == 200
    c = cl()
    assert c.post("/api/campanas/getnetonboarding/reactivar", json={"emp": "200003"}).status_code == 404          # no tiene baja
    assert c.post("/api/campanas/otra/reactivar", json={"emp": "200003"}).status_code == 404                       # campaña inexistente
    assert cl("sup@example.com", "Supervisor").post("/api/campanas/getnetonboarding/reactivar", json={"emp": "200003"}).status_code == 403


# ================================================================== Headcount y En vivo (Liderazgo y administración, solo Dirección)
def test_headcount_junta_al_personal_de_todas_las_campanas_y_solo_dirige_direccion(base):
    assert crear().status_code == 200
    c = cl()
    j = c.get("/api/campanas/headcount").json()
    por = {(f["campana"], f["emp"]): f for f in j["filas"]}
    assert ("getnetonboarding", "200003") in por and ("getnetonboarding", "200001") in por       # agente y supervisor de la campaña
    a = por[("getnetonboarding", "200003")]
    assert a["rol"] == "agente" and (a["ent"], a["sal"], a["ci"], a["cf"]) == ("09:00", "18:00", "14:00", "15:00") and a["campana_nombre"] == "Getnet Onboarding"
    assert por[("getnetonboarding", "200001")]["rol"] == "supervisor"
    assert j["total"] == len(j["filas"]) and j["por_rol"]["agente"] >= 1
    assert cl("sup@example.com", "Supervisor").get("/api/campanas/headcount").status_code == 403


def test_headcount_no_trae_a_quien_esta_de_baja(base):
    assert crear().status_code == 200
    c = cl()
    assert c.post("/api/campanas/getnetonboarding/baja", json={"emp": "200003", "fecha": HOYS, "motivo": "Renuncia voluntaria"}).status_code == 200
    emps = {f["emp"] for f in c.get("/api/campanas/headcount").json()["filas"]}
    assert "200003" not in emps and "200001" in emps
    assert c.post("/api/campanas/getnetonboarding/reactivar", json={"emp": "200003"}).status_code == 200
    assert "200003" in {f["emp"] for f in c.get("/api/campanas/headcount").json()["filas"]}


def test_en_vivo_muestra_a_los_agentes_de_todas_las_campanas_con_su_estado(base):
    assert crear().status_code == 200
    a = _agente_en_linea()
    j = cl().get("/api/auxiliares/en-vivo").json()
    por = {x["num"]: x for x in j["agentes"]}
    ana = por["200003"]
    assert ana["campana"] == "getnetonboarding" and ana["campana_nombre"] == "Getnet Onboarding" and ana["estado"] == "on" and ana["estado_texto"] == "En línea"
    assert ana["checada"] == "09:00" and ana["entrada"] is not None and ana["tu"] == "09:00–18:00"
    assert por["200004"]["estado"] is None                                                         # no ha iniciado
    assert j["resumen"]["en_linea"] == 1 and j["resumen"]["sin_iniciar"] >= 1 and j["total"] == len(j["agentes"])
    assert cl("sup@example.com", "Supervisor").get("/api/auxiliares/en-vivo").status_code == 403


def _agente_en_linea():
    from tests.test_campanas import _agente, _checa
    c = _agente()
    _checa()
    assert c.post("/api/auxiliares/iniciar", json={"modo": "ofi"}).status_code == 200
    return c


# ================================================================== Bloqueo del equipo: un auxiliar (comida, personal…) no se pierde si la pantalla se queda sin latidos un rato
from tests.test_auxiliares import activa, agente_http, avanza, pasa, reloj, _inicia, _sup, NUM as ANUM  # noqa: E402,F401


def _yo(c):
    return c.get("/api/auxiliares/yo").json()


def test_un_auxiliar_declarado_sigue_corriendo_aunque_el_equipo_se_bloquee(reloj):
    """El agente pone «Personal», bloquea la computadora 25 min (sin latidos) y al desbloquear el contador sigue desde que se fue: ese tiempo cuenta."""
    activa(); c = agente_http(); _inicia(c)
    pasa(reloj, c, 60)
    assert c.post("/api/auxiliares/estado", json={"estado": "per"}).json()["desde"] == 600
    pasa(reloj, c, 2)
    avanza(reloj, minutes=25)                                                    # bloqueó el equipo: ni un latido
    ag = [x for x in _sup().get("/api/auxiliares/conekta/hoy").json()["agentes"] if x["num"] == ANUM][0]
    assert ag["segs"][-1]["s"] == "per" and ag["segs"][-1]["b"] is None            # el supervisor sigue viéndolo en Personal, no «sin conexión»
    assert c.post("/api/auxiliares/latido").json()["abierta"] is True              # desbloquea y la pantalla manda su latido
    y = _yo(c)
    assert [g["s"] for g in y["segs"]] == ["on", "per"] and y["estado"] == "per" and y["desde"] == 600      # un solo tramo de Personal, sin hueco


def test_la_comida_con_el_equipo_bloqueado_cuenta_completa(reloj):
    activa(); c = agente_http(); _inicia(c)
    pasa(reloj, c, 120)
    c.post("/api/auxiliares/estado", json={"estado": "com"})
    avanza(reloj, minutes=50)                                                    # se fue a comer y bloqueó el equipo
    assert c.post("/api/auxiliares/latido").json()["abierta"] is True
    r = c.post("/api/auxiliares/estado", json={"estado": "on"}).json()
    com = [g for g in r["segs"] if g["s"] == "com"]
    assert len(com) == 1 and round(com[0]["b"] - com[0]["a"]) == 50


def test_en_linea_sin_latido_sigue_quedando_sin_conexion(reloj):
    activa(); c = agente_http(); _inicia(c)
    pasa(reloj, c, 30)
    avanza(reloj, minutes=10)
    assert c.post("/api/auxiliares/latido").json()["abierta"] is True
    y = _yo(c)
    assert [g["s"] for g in y["segs"]] == ["on", "on"] and y["segs"][0]["b"] == 570 and y["segs"][1]["a"] == 580


def test_un_auxiliar_olvidado_mucho_tiempo_si_se_corta(reloj):
    activa(); c = agente_http(); _inicia(c)
    pasa(reloj, c, 60)
    c.post("/api/auxiliares/estado", json={"estado": "per"})
    pasa(reloj, c, 2)
    avanza(reloj, hours=3)                                                       # se fue sin cerrar la pantalla: no se le cuentan 3 horas de baño
    assert c.post("/api/auxiliares/latido").json()["abierta"] is True
    y = _yo(c)
    assert [g["s"] for g in y["segs"]] == ["on", "per", "per"] and y["segs"][1]["b"] == 602


# ================================================================== Botón «Activar avisos»: la falla se ve (no se borra al repintar) y la clave mal escrita se detecta
def test_clave_vapid_valida_y_mal_escrita(monkeypatch):
    from app.guardias import push
    buena = "BE6prZlXVLKCY093imNucxT4eoubrrqajXm_irwXZacQxn_Swuv4U_fBo0L-vMJQU-37XQob2UZLcO11qcph5Ek"
    monkeypatch.setenv("GUARDIA_PUSH_PUBLICA", buena)
    assert push.clave_valida() is True
    for mala in ('"' + buena + '"', buena[:-3], "PUB", "", buena.replace("_", "/")):
        monkeypatch.setenv("GUARDIA_PUSH_PUBLICA", mala)
        assert push.clave_valida() is False


def test_las_paginas_conservan_el_motivo_de_la_falla_al_activar_avisos():
    import os
    base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend")
    for f in ("auxiliares.html", "guardia.html"):
        h = open(os.path.join(base, f), encoding="utf-8").read()
        assert "err||AV.err||''" in h.replace(" ", "") and "function errAviso" in h and "conTope(" in h        # el error sobrevive al repintado y cada paso tiene tope de tiempo
        assert "clave_ok" in h and "InvalidStateError" in h


# ================================================================== Lo que captura el supervisor manda sobre el checador (el biométrico falló)
def _con_sup(codigo, fecha="2026-11-23", cache=None):
    ds = {"agents": [{"num": NUM, "name": NOMBRE, "days": {fecha: codigo}}]}
    cache = cache if cache is not None else {"days": {NUM: {"2026-11-20": {"e": 540, "i": []}}}, "hoy": {"fecha": fecha, "p": {}}}
    hor = {"ent": 540, "sal": 1080, "hist": []}
    return registro.codigos("contracargos", NUM, NOMBRE, fecha, fecha, hoy=dt.date(2026, 11, 23), ahora_min=10 * 60 + 30, cache=cache, ds=ds, hor=hor)


def test_el_supervisor_corrige_una_falta_del_checador_y_el_agente_lo_ve():
    assert _cods({"days": {NUM: {"2026-11-20": {"e": 540, "i": []}}}, "hoy": {"fecha": "2026-11-23", "p": {}}})["2026-11-23"]["c"] == "FI"      # el checador falló: sale falta
    assert _con_sup("AM")["2026-11-23"]["c"] == "A"                    # el supervisor marca «asistencia a mano»
    assert _con_sup("RM")["2026-11-23"]["c"] == "R"
    assert _con_sup("FJ")["2026-11-23"]["c"] == "FJ" and _con_sup("V")["2026-11-23"]["c"] == "V"
    # y si el checador sí trae entrada tarde pero el supervisor la perdona como asistencia, manda el supervisor
    tarde = {"days": {NUM: {"2026-11-23": {"e": 9 * 60 + 40, "i": []}}}, "hoy": {"fecha": "2026-11-23", "p": {}}}
    assert _cods(tarde)["2026-11-23"]["c"] == "R" and _con_sup("AM", cache=tarde)["2026-11-23"]["c"] == "A"
