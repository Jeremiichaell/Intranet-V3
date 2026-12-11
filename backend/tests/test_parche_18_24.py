"""Parche 18.24: récord de asistencia del agente y solicitud de vacaciones (solicitar → autorizar/rechazar, correos, V automática, regla de 14 días)."""
import datetime as dt
import json
import os

import pytest

from app.asistencia import registro, store, vacaciones
from app.checadas import store as cstore
from app.notify import mailer
from app.notify import vacaciones as nvac
from test_asistencia import client  # noqa: F401
from test_guardia import PW, activa, agente_http, entorno, http  # noqa: F401  (entorno: fixture autouse)

NUM = "88514"
NOMBRE = "Ana María Pérez López"
HOY = dt.date.today()


@pytest.fixture(autouse=True)
def mundo(monkeypatch, entorno):
    monkeypatch.setattr(store, "VAC_ANTICIPACION_DIAS", 14)
    import shutil
    d = store.data_dir()                                                     # cada prueba parte con Asistencia y solicitudes vacías
    for n in os.listdir(d):
        q = os.path.join(d, n)
        shutil.rmtree(q) if os.path.isdir(q) else os.unlink(q)
    pd = os.environ["PERIOD_DATA_PATH"]
    with open(pd, "w", encoding="utf-8") as f:
        json.dump({"periods": {}, "agentes_numeros": [{"num": NUM, "nombre": NOMBRE, "activo": True}, {"num": "44591", "nombre": "Luis Gómez Ruiz", "activo": True}],
                   "agentes_horarios": [{"num": NUM, "nombre": NOMBRE, "entrada": "09:00", "salida": "18:00"},
                                        {"num": "44591", "nombre": "Luis Gómez Ruiz", "entrada": "13:00", "salida": "22:00"}]}, f)
    enviados = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, html=None: (enviados.append({"to": to, "subject": subject, "text": text}), (True, "ok"))[1])
    yield enviados


def iso(n):
    return (HOY + dt.timedelta(days=n)).isoformat()


# ================================================================== récord: la misma regla que el dash
def _rec(**dias):
    return {"days": {NUM: dias}}


def _cods(cache, ds=None, desde="2026-11-02", hasta="2026-11-08", hoy=dt.date(2026, 11, 8), ahora_min=17 * 60, hor=None):
    hor = hor or {"ent": 540, "sal": 1080, "hist": []}
    return registro.codigos("conekta", NUM, NOMBRE, desde, hasta, hoy=hoy, ahora_min=ahora_min, cache=cache, ds=ds or {"agents": []}, hor=hor)


def test_entrada_hasta_el_minuto_10_es_asistencia_y_desde_el_11_retardo():
    c = _cods(_rec(**{"2026-11-02": {"e": 540 + 10, "i": []}, "2026-11-03": {"e": 540 + 11, "i": []}, "2026-11-04": {"e": 530, "i": []}}))
    assert c["2026-11-02"]["c"] == "A" and c["2026-11-03"]["c"] == "R" and c["2026-11-04"]["c"] == "A"


def test_dia_de_semana_sin_checada_ya_pasado_es_falta_pero_el_fin_de_semana_no():
    c = _cods(_rec(**{"2026-11-02": {"e": 540, "i": []}}))
    assert c["2026-11-03"]["c"] == "FI" and c["2026-11-06"]["c"] == "FI"       # lunes con checada abre el cálculo; martes a viernes sin checada = falta
    assert "2026-11-07" not in c and "2026-11-08" not in c                      # sábado y domingo no se adivinan


def test_lo_que_pone_el_supervisor_manda_sobre_las_checadas():
    ds = {"agents": [{"name": NOMBRE, "days": {"2026-11-03": "V", "2026-11-04": "D", "2026-11-05": "AM", "2026-11-06": "RM", "2026-11-02": "FJ"}}]}
    c = _cods(_rec(**{"2026-11-02": {"e": 700, "i": []}, "2026-11-03": {"e": 540, "i": []}}), ds=ds)
    assert c["2026-11-02"]["c"] == "FJ" and c["2026-11-03"]["c"] == "V" and c["2026-11-04"]["c"] == "D"
    assert c["2026-11-05"]["c"] == "A" and c["2026-11-06"]["c"] == "R"          # asistencia y retardo puestos a mano


def test_falta_oficial_de_rh_cuenta_aunque_sea_fin_de_semana():
    c = _cods(_rec(**{"2026-11-02": {"e": 540, "i": []}, "2026-11-07": {"e": None, "i": ["Falta"]}}))
    assert c["2026-11-07"]["c"] == "FI"


def test_hoy_sin_checada_es_falta_solo_pasada_una_hora_de_su_entrada():
    cache = _rec(**{"2026-11-06": {"e": 540, "i": []}})
    antes = _cods(cache, desde="2026-11-09", hasta="2026-11-09", hoy=dt.date(2026, 11, 9), ahora_min=9 * 60 + 30)
    despues = _cods(cache, desde="2026-11-09", hasta="2026-11-09", hoy=dt.date(2026, 11, 9), ahora_min=10 * 60 + 1)
    assert "2026-11-09" not in antes and despues["2026-11-09"]["c"] == "FI"


def test_sin_ninguna_checada_no_se_adivina_nada_solo_las_incidencias():
    ds = {"agents": [{"name": NOMBRE, "days": {"2026-11-03": "V"}}]}
    c = _cods({"days": {}}, ds=ds)
    assert list(c) == ["2026-11-03"] and c["2026-11-03"]["c"] == "V"


def test_guardia_de_fin_de_semana():
    ds = {"agents": [{"name": NOMBRE, "days": {"2026-11-07": "G", "2026-11-08": "G"}, "gh": {"2026-11-08": [600, 900]}}]}
    c = _cods(_rec(**{"2026-11-02": {"e": 540, "i": []}, "2026-11-07": {"e": 545, "g": 1, "i": []}}), ds=ds, hoy=dt.date(2026, 11, 9))
    assert c["2026-11-07"]["c"] == "A"                                         # entró en su guardia
    assert c["2026-11-08"]["c"] == "FI"                                        # no entró y ya pasó el día


def test_horario_vigente_ese_dia():
    hor = {"ent": 600, "sal": 1140, "hist": [{"desde": "2026-10-01", "ent": 540, "sal": 1080}, {"desde": "2026-11-05", "ent": 600, "sal": 1140}]}
    c = _cods(_rec(**{"2026-11-02": {"e": 560, "i": []}, "2026-11-05": {"e": 560, "i": []}}), hor=hor)
    assert c["2026-11-02"]["c"] == "R" and c["2026-11-05"]["c"] == "A"          # el 2 el horario era 9:00; desde el 5 es 10:00


def test_el_mes_trae_totales_dias_y_oculta_el_futuro_calculado():
    ds = {"agents": [{"name": NOMBRE, "days": {"2026-11-12": "V", "2026-11-13": "V", "2026-11-04": "D"}}]}
    r = registro.mes("conekta", NUM, NOMBRE, "2026-11", hoy=dt.date(2026, 11, 9), cache=_rec(**{"2026-11-02": {"e": 540, "s": 1085, "i": []}, "2026-11-03": {"e": 560, "i": []}}), ds=ds,
                     hor={"ent": 540, "sal": 1080, "hist": []}, ahora_min=9 * 60)
    t = r["totales"]
    assert t["A"] == 1 and t["R"] == 1 and t["D"] == 1 and t["V"] == 2 and t["FI"] == 2          # jueves 5 y viernes 6; hoy lunes 9 a las 9:00 todavía no es falta
    assert r["titulo"] == "Noviembre de 2026"
    assert [d["fecha"] for d in r["dias"] if d["futuro"]] == ["2026-11-12", "2026-11-13"]
    assert r["dias"][0]["entrada"] == "09:00" and r["dias"][0]["salida"] == "18:05"
    with pytest.raises(ValueError):
        registro.mes("conekta", NUM, NOMBRE, "2026-09", hoy=dt.date(2026, 11, 9))


# ================================================================== solicitudes: reglas
def test_menos_de_14_dias_no_se_puede_y_el_mensaje_no_habla_de_urgentes():
    with pytest.raises(ValueError) as e:
        vacaciones.solicitar("conekta", NUM, NOMBRE, iso(13), iso(14))
    m = str(e.value)
    assert "14 días naturales" in m and vacaciones.fmt(HOY + dt.timedelta(days=14)) in m
    assert "urgente" not in m.lower() and "VU" not in m and "supervisor" not in m.lower()
    it = vacaciones.solicitar("conekta", NUM, NOMBRE, iso(14), iso(16))
    assert it["estado"] == "pendiente" and it["dias"] == 3


def test_validaciones_de_fechas_cruce_y_limite():
    with pytest.raises(ValueError):
        vacaciones.solicitar("conekta", NUM, NOMBRE, iso(20), iso(19))
    with pytest.raises(ValueError):
        vacaciones.solicitar("conekta", NUM, NOMBRE, iso(20), iso(60))                  # más de 30 días
    with pytest.raises(ValueError):
        vacaciones.solicitar("conekta", NUM, NOMBRE, "no-es-fecha", "x")
    vacaciones.solicitar("conekta", NUM, NOMBRE, iso(20), iso(22))
    with pytest.raises(ValueError) as e:
        vacaciones.solicitar("conekta", NUM, NOMBRE, iso(22), iso(24))
    assert "se cruza" in str(e.value)
    vacaciones.solicitar("conekta", NUM, NOMBRE, iso(30), iso(31))
    vacaciones.solicitar("conekta", NUM, NOMBRE, iso(40), iso(41))
    with pytest.raises(ValueError) as e:
        vacaciones.solicitar("conekta", NUM, NOMBRE, iso(50), iso(51))
    assert "3 solicitudes" in str(e.value)
    otro = vacaciones.solicitar("conekta", "44591", "Luis Gómez Ruiz", iso(20), iso(22))   # otra persona puede las mismas fechas
    assert otro["estado"] == "pendiente"


def test_cancelar_solo_lo_propio_y_pendiente():
    it = vacaciones.solicitar("conekta", NUM, NOMBRE, iso(20), iso(22))
    with pytest.raises(LookupError):
        vacaciones.cancelar("conekta", it["id"], "44591")
    assert vacaciones.cancelar("conekta", it["id"], NUM)["estado"] == "cancelada"
    with pytest.raises(ValueError):
        vacaciones.cancelar("conekta", it["id"], NUM)
    assert vacaciones.solicitar("conekta", NUM, NOMBRE, iso(20), iso(22))["estado"] == "pendiente"        # lo cancelado libera las fechas


def test_autorizar_marca_v_en_asistencia_aunque_ya_pasaron_los_14_dias():
    hace = HOY - dt.timedelta(days=10)                                                  # se solicitó hace 10 días para dentro de 14 días desde entonces
    desde = (hace + dt.timedelta(days=14)).isoformat()                                   # = dentro de 4 días: hoy ya no cumple el lineamiento, pero la solicitud sí lo cumplió
    it = vacaciones.solicitar("conekta", NUM, NOMBRE, desde, (hace + dt.timedelta(days=16)).isoformat(), hoy=hace)
    with pytest.raises(ValueError):
        store.apply_incidencia("conekta", "x", [NOMBRE], desde, desde, "V")             # a mano, hoy, sí se rechazaría
    r = vacaciones.autorizar("conekta", it["id"], "rodrigo@x.com", "Rodrigo Contreras")
    assert r["estado"] == "autorizada" and r["resuelta_por"] == "Rodrigo Contreras"
    a = store.load("conekta")["agents"][0]
    assert [a["days"][d] for d in sorted(a["days"])] == ["V", "V", "V"] and a["name"] == NOMBRE
    with pytest.raises(ValueError) as e:
        vacaciones.autorizar("conekta", it["id"], "otro@x.com")
    assert "ya estaba autorizada" in str(e.value)


def test_rechazar_pide_motivo_y_no_marca_nada():
    it = vacaciones.solicitar("conekta", NUM, NOMBRE, iso(20), iso(22))
    with pytest.raises(ValueError):
        vacaciones.rechazar("conekta", it["id"], "x@x.com", "   ")
    r = vacaciones.rechazar("conekta", it["id"], "x@x.com", "Hay cierre de mes esos días", "Rodrigo")
    assert r["estado"] == "rechazada" and r["motivo_rechazo"] == "Hay cierre de mes esos días"
    assert store.load("conekta") is None
    with pytest.raises(ValueError):
        vacaciones.autorizar("conekta", it["id"], "x@x.com")


def test_el_correo_dice_lo_que_corresponde_en_cada_paso(mundo):
    it = vacaciones.solicitar("conekta", NUM, NOMBRE, iso(20), iso(22))
    nvac.notify("solicitada", it, NOMBRE)
    it2 = vacaciones.autorizar("conekta", it["id"], "r@x.com", "Rodrigo")
    nvac.notify("autorizada", it2, "Rodrigo · r@x.com")
    it3 = vacaciones.solicitar("conekta", NUM, NOMBRE, iso(30), iso(31))
    it3 = vacaciones.rechazar("conekta", it3["id"], "r@x.com", "No hay cobertura", "Rodrigo")
    nvac.notify("rechazada", it3, "Rodrigo · r@x.com")
    s = [m["subject"] for m in mundo]
    assert s[0].startswith("[Inovitz] Vacaciones solicitadas · " + NOMBRE) and s[1].startswith("[Inovitz] Vacaciones autorizadas") and s[2].startswith("[Inovitz] Vacaciones rechazadas")
    assert "todavía no las ha autorizado" in mundo[0]["text"] and "Pendiente de autorización del supervisor" in mundo[0]["text"]
    assert "Autorizó: Rodrigo · r@x.com" in mundo[1]["text"] and "Motivo: No hay cobertura" in mundo[2]["text"]
    assert all(set(m["to"]) == {"ramses.sanchez@grupocsi.com", "jeremy.resendiz@grupocsi.com"} for m in mundo)


# ================================================================== API de punta a punta
def _agente():
    activa()
    return agente_http()


def test_el_agente_ve_su_record_y_pide_vacaciones(mundo):
    c = _agente()
    r = c.get("/api/agente/registro")
    assert r.status_code == 200 and set(r.json()["totales"]) >= {"A", "R", "FI", "FJ", "V", "D"}
    assert c.get("/api/agente/registro?mes=2026-09").status_code == 400
    assert c.get("/api/agente/registro?mes=basura").status_code == 422
    v = c.get("/api/agente/vacaciones").json()
    assert v["anticipacion"] == 14 and v["solicitudes"] == [] and v["primera_fecha"] == iso(14)
    mal = c.post("/api/agente/vacaciones", json={"desde": iso(5), "hasta": iso(6)})
    assert mal.status_code == 400 and "14 días naturales" in mal.json()["detail"] and "urgente" not in mal.json()["detail"].lower()
    ok = c.post("/api/agente/vacaciones", json={"desde": iso(20), "hasta": iso(22)})
    assert ok.status_code == 200 and ok.json()["solicitudes"][0]["estado"] == "pendiente"
    assert "num" not in ok.json()["solicitudes"][0]                                     # nunca viaja el número de empleado
    assert [m["subject"].split(" · ")[0] for m in mundo] == ["[Inovitz] Vacaciones solicitadas"]            # correo desde el principio del flujo
    idv = ok.json()["solicitudes"][0]["id"]
    assert c.post(f"/api/agente/vacaciones/{idv}/cancelar").json()["solicitudes"][0]["estado"] == "cancelada"
    assert c.post("/api/agente/vacaciones/v-nada/cancelar").status_code == 404


def test_sin_sesion_de_agente_no_hay_acceso():
    assert http().get("/api/agente/registro").status_code == 401
    assert http().post("/api/agente/vacaciones", json={"desde": iso(20)}).status_code == 401
    assert client("Supervisor").get("/api/agente/vacaciones").status_code == 401       # un supervisor no es agente


def test_flujo_completo_solicita_autoriza_y_avisa(mundo):
    c = _agente()
    c.post("/api/agente/vacaciones", json={"desde": iso(20), "hasta": iso(22)})
    sup, dire = client("Supervisor"), client("Dirección", "dir@example.com")
    a = sup.get("/api/vacaciones/avisos").json()
    assert a["total_pendientes"] == 1 and a["campanas"][0]["campana"] == "conekta" and a["campanas"][0]["recientes"] == []
    p = a["campanas"][0]["pendientes"][0]
    assert p["nombre"] == NOMBRE and p["estado"] == "pendiente" and "num" not in p
    assert dire.get("/api/vacaciones/avisos").json()["total_pendientes"] == 1
    r = sup.post(f"/api/vacaciones/conekta/{p['id']}/autorizar")
    assert r.status_code == 200 and r.json()["total_pendientes"] == 0
    assert [m["subject"].split(" · ")[0] for m in mundo] == ["[Inovitz] Vacaciones solicitadas", "[Inovitz] Vacaciones autorizadas"]
    assert "Autorizó: Prueba · sup@example.com" in mundo[1]["text"]
    d = dire.get("/api/vacaciones/avisos").json()["campanas"][0]
    assert d["pendientes"] == [] and d["recientes"][0]["estado"] == "autorizada"          # Dirección ve que ya se autorizó
    assert sup.get("/api/vacaciones/avisos").json()["campanas"] == []                      # el supervisor ya no tiene nada pendiente
    ag = store.load("conekta")["agents"][0]["days"]
    assert sorted(ag.values()) == ["V", "V", "V"]
    sol = c.get("/api/agente/vacaciones").json()["solicitudes"][0]
    assert sol["estado"] == "autorizada" and sol["resuelta_por"] == "Prueba"
    assert sup.post(f"/api/vacaciones/conekta/{p['id']}/autorizar").status_code == 400    # ya autorizada


def test_rechazo_con_motivo_lo_ve_el_agente_y_avisa(mundo):
    c = _agente()
    c.post("/api/agente/vacaciones", json={"desde": iso(20), "hasta": iso(22)})
    sup = client("Supervisor")
    pid = sup.get("/api/vacaciones/avisos").json()["campanas"][0]["pendientes"][0]["id"]
    assert sup.post(f"/api/vacaciones/conekta/{pid}/rechazar", json={"motivo": "  "}).status_code == 400
    assert sup.post(f"/api/vacaciones/conekta/{pid}/rechazar", json={"motivo": "Esos días hay cierre"}).status_code == 200
    s = c.get("/api/agente/vacaciones").json()["solicitudes"][0]
    assert s["estado"] == "rechazada" and s["motivo_rechazo"] == "Esos días hay cierre"
    assert mundo[-1]["subject"].startswith("[Inovitz] Vacaciones rechazadas") and "Esos días hay cierre" in mundo[-1]["text"]
    assert store.load("conekta") is None


def test_el_agente_no_puede_resolver_ni_ver_los_avisos():
    c = _agente()
    c.post("/api/agente/vacaciones", json={"desde": iso(20)})
    assert c.get("/api/vacaciones/avisos").status_code == 403
    assert c.post("/api/vacaciones/conekta/v-x/autorizar").status_code == 403
    assert http().get("/api/vacaciones/avisos").status_code == 401


def test_solo_el_supervisor_de_la_campana_o_direccion_resuelve(monkeypatch):
    monkeypatch.setenv("ASISTENCIA_RESTRINGIR_SUPERVISOR", "on")
    monkeypatch.setenv("ASISTENCIA_SUPERVISORES_CONEKTA", "rodrigo@example.com")
    c = _agente()
    c.post("/api/agente/vacaciones", json={"desde": iso(20)})
    ajeno = client("Supervisor", "daniel@example.com")
    assert ajeno.get("/api/vacaciones/avisos").json()["campanas"] == []                    # no ve las solicitudes de una campaña que no supervisa
    assert ajeno.post("/api/vacaciones/conekta/v-x/autorizar").status_code == 403
    propio = client("Supervisor", "rodrigo@example.com")
    pid = propio.get("/api/vacaciones/avisos").json()["campanas"][0]["pendientes"][0]["id"]
    assert propio.post(f"/api/vacaciones/conekta/{pid}/autorizar").status_code == 200


def test_pendientes_van_de_la_mas_antigua_a_la_mas_reciente():
    a = vacaciones.solicitar("conekta", NUM, NOMBRE, iso(40), iso(41))
    b = vacaciones.solicitar("conekta", "44591", "Luis Gómez Ruiz", iso(20), iso(21))
    assert [x["id"] for x in vacaciones.pendientes("conekta")] == [a["id"], b["id"]]


# ================================================================== pantallas: lo que viaja al navegador
RAIZ = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend")


def _leer(n):
    with open(os.path.join(RAIZ, n), encoding="utf-8") as f:
        return f.read()


def test_la_pantalla_del_agente_no_menciona_la_vacacion_urgente():
    h = _leer("auxiliares.html")
    html = h[h.index('id="a-mi"'):h.index('<!-- /a-mi -->')]
    js = h[h.index("/* ---- mi asistencia y mis vacaciones"):h.index("/* ---- arranque")]
    for trozo in (html, js):
        assert "urgente" not in trozo.lower() and "VU" not in trozo and "Ramsés" not in trozo.replace("Ramsés y a Jeremy", "")


def test_el_dash_trae_la_bandeja_del_supervisor_una_sola_vez():
    h = _leer("dashboard.html")
    assert h.count("<!-- vac-ui:inicio -->") == 1 and h.count("<!-- vac-ui:fin -->") == 1
    assert "/api/vacaciones/avisos" in h and "window.__ncPaint" in h


# ================================================================== el récord también sirve a los agentes nuevos y a los de campañas nuevas
from tests import test_campanas as tcam                               # noqa: E402
from tests import test_equipo_conekta as teq                          # noqa: E402
from tests.test_campanas import base as base_campanas                 # noqa: E402,F401
from app.asistencia import vacaciones as _v                           # noqa: E402


def _http_agente(num, nombre):
    return tcam._agente(num, nombre)


def test_agente_de_campana_nueva_ve_su_record_y_pide_vacaciones(base_campanas, monkeypatch):
    monkeypatch.setattr(store, "VAC_ANTICIPACION_DIAS", 14)
    tcam.crear()                                                      # campaña nueva con Ana Lucía Soto (200003, 09:00–18:00)
    c = _http_agente("200003", "Ana Lucía Soto")
    hoy = vacaciones.hoy_local()
    r = c.get("/api/agente/registro")
    assert r.status_code == 200 and r.json()["mes"] == hoy.isoformat()[:7] and r.json()["totales"]["A"] == 0       # sin biométrico en campañas nuevas: no se adivina nada
    from app.campanas import store as cs
    slug = cs.campana_de("200003")
    assert slug == "getnetonboarding"
    d = (hoy - dt.timedelta(days=2)).isoformat()
    store.apply_incidencia(slug, "sup@x.com", ["Ana Lucía Soto"], d, d, "D", None, None)                                  # lo que captura el supervisor sí se ve
    mes = c.get("/api/agente/registro?mes=" + d[:7]).json()                                                              # el mes de esa fecha: los días 1 y 2 «hoy menos 2» cae en el mes anterior
    assert any(x["fecha"] == d and x["codigo"] == "D" for x in mes["dias"]) and mes["totales"]["D"] == 1
    ok = c.post("/api/agente/vacaciones", json={"desde": iso(20), "hasta": iso(21)})
    assert ok.status_code == 200 and ok.json()["solicitudes"][0]["estado"] == "pendiente"
    assert c.get("/api/agente/registro").json()["campana_nombre"] == "Getnet Onboarding"
    sup = tcam.cl("sup@example.com", "Supervisor")
    av = sup.get("/api/vacaciones/avisos").json()
    assert av["campanas"][0]["campana"] == slug and av["campanas"][0]["pendientes"][0]["nombre"] == "Soto Ana Lucía"             # nombre del catálogo; el dash empata nombres sin importar el orden (normName)
    pid = av["campanas"][0]["pendientes"][0]["id"]
    assert sup.post(f"/api/vacaciones/{slug}/{pid}/autorizar").status_code == 200
    ags = store.load(slug)["agents"]
    assert len(ags) == 1                                              # el supervisor y el flujo de vacaciones escriben sobre la misma persona (los nombres se empatan sin importar el orden)
    assert sorted(v for v in ags[0]["days"].values() if v == "V") == ["V", "V"] and "D" in ags[0]["days"].values()


def test_campana_nueva_con_checadas_usa_su_horario_para_retardos_y_faltas(base_campanas):
    tcam.crear()
    from app.campanas import store as cs
    slug = cs.campana_de("200003")
    hor = registro.horario(slug, "200003")
    assert hor and hor["ent"] == 540 and hor["sal"] == 1080
    cache = {"days": {"200003": {"2026-11-02": {"e": 540 + 20, "i": []}}}}                       # llegó a las 9:20
    c = registro.codigos(slug, "200003", "Ana Lucía Soto", "2026-11-02", "2026-11-04", hoy=dt.date(2026, 11, 5), ahora_min=17 * 60, cache=cache, ds={"agents": []}, hor=hor)
    assert c["2026-11-02"]["c"] == "R" and c["2026-11-03"]["c"] == "FI" and c["2026-11-04"]["c"] == "FI"


def test_alta_nueva_de_conekta_con_horario_de_la_alta(base_campanas):
    teq.datos(); teq.alta()                                           # Ana María López Ruiz (91000) dada de alta en el dash, 09:00–18:00; aún no está en period_data.json
    hor = registro.horario("conekta", "91000")
    assert hor and hor["ent"] == 540 and hor["sal"] == 1080
    cache = {"days": {"91000": {"2026-11-02": {"e": 540 + 15, "i": []}}}}
    c = registro.codigos("conekta", "91000", "Ana Maria Lopez Ruiz", "2026-11-02", "2026-11-03", hoy=dt.date(2026, 11, 4), ahora_min=17 * 60, cache=cache, ds={"agents": []}, hor=hor)
    assert c["2026-11-02"]["c"] == "R" and c["2026-11-03"]["c"] == "FI"


# ================================================================== el supervisor decide dentro de «Retros de asistencia»: previa y permisos por campaña
def _pide(c, **k):
    r = c.post("/api/agente/vacaciones", json=k or {"desde": iso(20), "hasta": iso(22)})
    assert r.status_code == 200, r.text
    return r.json()["solicitudes"][0]["id"]


def test_la_previa_trae_el_record_los_dias_y_quien_mas_tiene_esas_fechas(mundo):
    c = _agente()
    pid = _pide(c)
    vacaciones.solicitar("conekta", "44591", "Luis Gómez Ruiz", iso(21), iso(25))                   # otro agente que se cruza
    vacaciones.solicitar("conekta", "44591", "Luis Gómez Ruiz", iso(60), iso(61))                   # este no se cruza
    p = client("Supervisor").get(f"/api/vacaciones/conekta/{pid}/previa").json()
    assert p["nombre"] == NOMBRE and p["dias"] == 3 and [d["fecha"] for d in p["rango"]] == [iso(20), iso(21), iso(22)]
    assert "totales" in p["mes"] and set(p["mes"]["totales"]) >= {"A", "R", "FI", "V"}
    assert [t["nombre"] for t in p["traslapes"]] == ["Luis Gómez Ruiz"] and p["traslapes"][0]["estado"] == "pendiente"
    assert "num" not in json.dumps(p)                                                                  # nunca viaja el número de empleado
    assert client("Dirección", "dir@example.com").get(f"/api/vacaciones/conekta/{pid}/previa").status_code == 200
    assert client("Supervisor").get("/api/vacaciones/conekta/v-no-existe/previa").status_code == 404


def test_previsualizar_no_cambia_nada(mundo):
    c = _agente()
    pid = _pide(c)
    client("Supervisor").get(f"/api/vacaciones/conekta/{pid}/previa")
    assert c.get("/api/agente/vacaciones").json()["solicitudes"][0]["estado"] == "pendiente" and mundo and len(mundo) == 1          # solo el correo de «solicitada»
    assert store.load("conekta") is None


def test_supervisor_de_otra_campana_o_sin_campana_no_ve_ni_decide(monkeypatch):
    monkeypatch.setenv("ASISTENCIA_RESTRINGIR_SUPERVISOR", "on")
    monkeypatch.setenv("ASISTENCIA_SUPERVISORES_CONEKTA", "rodrigo@example.com")
    monkeypatch.setenv("ASISTENCIA_SUPERVISORES_GETNET", "daniel@example.com")
    c = _agente()
    pid = _pide(c)
    for correo in ("daniel@example.com", "nadie@example.com"):                                         # el de Getnet y uno que no está registrado en ninguna campaña
        s = client("Supervisor", correo)
        assert s.get("/api/vacaciones/avisos").json()["total_pendientes"] == 0
        assert s.get(f"/api/vacaciones/conekta/{pid}/previa").status_code == 403
        assert s.post(f"/api/vacaciones/conekta/{pid}/autorizar").status_code == 403
        assert s.post(f"/api/vacaciones/conekta/{pid}/rechazar", json={"motivo": "no"}).status_code == 403
    assert c.get("/api/agente/vacaciones").json()["solicitudes"][0]["estado"] == "pendiente"           # nada cambió
    assert store.load("conekta") is None
    r = client("Supervisor", "rodrigo@example.com")                                                    # el de la campaña sí
    assert r.get("/api/vacaciones/avisos").json()["total_pendientes"] == 1
    assert r.post(f"/api/vacaciones/conekta/{pid}/autorizar").status_code == 200


def test_la_campana_solo_muestra_lo_de_la_campana_de_cada_supervisor(base_campanas, monkeypatch):
    monkeypatch.setenv("ASISTENCIA_RESTRINGIR_SUPERVISOR", "on")
    monkeypatch.setenv("ASISTENCIA_SUPERVISORES_CONEKTA", "rodrigo@example.com")
    vacaciones.solicitar("conekta", NUM, NOMBRE, iso(20), iso(21))
    assert client("Supervisor", "rodrigo@example.com").get("/api/vacaciones/avisos").json()["campanas"][0]["campana"] == "conekta"
    assert client("Supervisor", "otro@example.com").get("/api/vacaciones/avisos").json()["campanas"] == []
    assert [x["campana"] for x in client("Dirección", "dir@example.com").get("/api/vacaciones/avisos").json()["campanas"]] == ["conekta"]


def test_el_cuadro_de_retros_trae_las_alertas_y_las_solicitudes():
    h = _leer("dashboard.html")
    assert "window.__vacRows" in h and "window.__vacN" in h and "__asRetRefresh" in h
    assert "Tienes pendiente" in h and "solicitudes de vacaciones por aprobar" in h and "data-va=\"prev\"" in h and "Previsualizar" in h
