"""Parche 18.25: avisos de tiempo de Comida (60 min) y Personal (15 min): pantalla del agente, campana del supervisor y notificación suave al agente."""
import datetime as dt
import os

import pytest

from app.auxiliares import limites
from app.guardias import push, vigilancia
from test_asistencia import client  # noqa: F401
from test_auxiliares import NUM, _inicia, pasa, reloj  # noqa: F401  (reloj: fixture autouse con el reloj y la plantilla de prueba)
from test_guardia import activa, agente_http, entorno  # noqa: F401


def S(s, a, b=None):
    return {"s": s, "a": a, "b": b, "nota": None}


# ---------------------------------------------------------------- la regla
def test_comida_suma_todo_el_dia_y_un_corte_no_reinicia_el_reloj():
    segs = [S("on", 540, 700), S("com", 700, 730), S("com", 740, 775), S("on", 775, 800)]
    c = [x for x in limites.corridas(segs, 800) if x["estado"] == "com"][0]
    assert round(c["usado"]) == 65 and c["sobre"] == pytest.approx(5) and not c["abierta"]


def test_personal_junta_los_tramos_seguidos_y_separa_las_idas():
    segs = [S("on", 540, 600), S("per", 600, 608), S("per", 612, 620), S("on", 620, 700), S("per", 700, 710), S("on", 710, 720)]
    per = [x for x in limites.corridas(segs, 720) if x["estado"] == "per"]
    assert [round(x["usado"]) for x in per] == [16, 10]                     # la primera ida se pasó de 15; la segunda no
    assert [x["sobre"] > 0 for x in per] == [True, False]


def test_el_tramo_abierto_cuenta_hasta_ahora():
    c = limites.abierta([S("on", 540, 600), S("com", 600, None)], 665)
    assert c["estado"] == "com" and c["usado"] == 65 and c["abierta"] and c["sobre"] == 5
    assert limites.abierta([S("on", 540, None)], 700) is None


# ---------------------------------------------------------------- campana del supervisor
def _sup(perfil="Supervisor"):
    return client(perfil)


def test_el_supervisor_recibe_el_aviso_mientras_sigue_pasado_y_un_rato_despues(reloj):
    activa(); a = agente_http(); _inicia(a)
    assert a.post("/api/auxiliares/estado", json={"estado": "com"}).status_code == 200
    pasa(reloj, a, 55)
    assert _sup().get("/api/auxiliares/avisos").json()["total_ahora"] == 0               # todavía dentro de su hora
    pasa(reloj, a, 10)
    r = _sup().get("/api/auxiliares/avisos").json()
    assert r["total_ahora"] == 1
    x = r["campanas"][0]["excesos"][0]
    assert r["campanas"][0]["campana"] == "conekta" and x["estado"] == "com" and x["abierta"] and x["sobre"] >= 4 and x["limite"] == 60 and "Ana" in x["nombre"]
    assert a.post("/api/auxiliares/estado", json={"estado": "on"}).status_code == 200
    r2 = _sup().get("/api/auxiliares/avisos").json()
    assert r2["total_ahora"] == 0 and r2["campanas"][0]["excesos"][0]["abierta"] is False and r2["campanas"][0]["excesos"][0]["clave"] == x["clave"]   # misma clave: la campana no lo vuelve a marcar como nuevo
    pasa(reloj, a, 70)
    assert _sup().get("/api/auxiliares/avisos").json()["campanas"] == []                 # pasada una hora ya no estorba


def test_personal_se_avisa_a_los_15_minutos(reloj):
    activa(); a = agente_http(); _inicia(a)
    a.post("/api/auxiliares/estado", json={"estado": "per"})
    pasa(reloj, a, 14)
    assert _sup().get("/api/auxiliares/avisos").json()["total_ahora"] == 0
    pasa(reloj, a, 3)
    x = _sup("Dirección").get("/api/auxiliares/avisos").json()["campanas"][0]["excesos"][0]
    assert x["estado"] == "per" and x["abierta"] and x["limite"] == 15


def test_solo_supervisor_o_direccion_ven_los_avisos(reloj):
    assert client().get("/api/auxiliares/avisos").status_code == 401
    assert client("Calidad").get("/api/auxiliares/avisos").status_code == 403
    activa(); a = agente_http()
    assert a.get("/api/auxiliares/avisos").status_code in (401, 403)             # el agente nunca ve lo de otros


# ---------------------------------------------------------------- lo que ve el agente
def test_la_pantalla_recibe_los_limites_del_servidor(reloj):
    activa(); a = agente_http(); _inicia(a)
    assert a.get("/api/auxiliares/yo").json()["limites"] == {"com": {"lim": 60, "aviso": 10}, "des": {"lim": 15, "aviso": 3}, "per": {"lim": 15, "aviso": 3}}


def test_un_limite_distinto_por_variable_de_entorno(monkeypatch):
    monkeypatch.setitem(limites.LIMITE, "per", 20)
    assert limites.corridas([S("per", 600, 618)], 700)[0]["sobre"] == 0
    assert limites.corridas([S("per", 600, 625)], 700)[0]["sobre"] == 5


# ---------------------------------------------------------------- notificación suave al dispositivo del agente
def test_el_agente_recibe_un_solo_aviso_cuando_ya_casi_termina(reloj, monkeypatch):
    activa(); a = agente_http(); _inicia(a)
    a.post("/api/auxiliares/estado", json={"estado": "com"})
    pasa(reloj, a, 40)
    assert limites.por_terminar() == []                                         # le sobran 20 min: sin aviso
    pasa(reloj, a, 14)
    pt = limites.por_terminar()
    assert len(pt) == 1 and pt[0]["estado"] == "com" and 0 < pt[0]["resta"] <= 10
    enviados = []
    monkeypatch.setattr(push, "configurado", lambda: True)
    monkeypatch.setattr(push, "alcanzable", lambda num: True)
    monkeypatch.setattr(push, "avisar", lambda num, clave, av, now=None, ttl_seg=900: enviados.append((num, clave, av)) or True)
    vigilancia._push_limites(reloj["v"])
    assert len(enviados) == 1 and enviados[0][0] == NUM and "comida" in enviados[0][2]["cuerpo"] and enviados[0][1].endswith("|lim")
    pasa(reloj, a, 8)
    assert limites.por_terminar() == []                                         # ya se pasó: el aviso de «por terminar» no sigue


def test_el_texto_del_aviso_es_suave_y_no_lleva_datos_de_nadie():
    for est in ("com", "per"):
        t = push.aviso_limite(est, 5)
        assert t["requiere"] is False and "supervisor" not in t["cuerpo"].lower() and "5 min" in t["cuerpo"]


# ---------------------------------------------------------------- lo que viaja al navegador
RAIZ = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend")


def _leer(n):
    with open(os.path.join(RAIZ, n), encoding="utf-8") as f:
        return f.read()


def test_la_pantalla_del_agente_trae_el_mensaje_suave():
    h = _leer("auxiliares.html")
    assert 'id="a-limm"' in h and "está por terminar" in h and "Ya pasaste" in h and "usoLim" in h


def test_el_dash_trae_la_campana_de_limites_una_vez_y_cuenta_igual_que_el_servidor():
    h = _leer("dashboard.html")
    assert h.count("<!-- lim-ui:inicio -->") == 1 and h.count("<!-- lim-ui:fin -->") == 1
    assert "/api/auxiliares/avisos" in h and "function lruns" in h


# ---------------------------------------------------------------- el supervisor ve lo de ayer y solo lo operativo
def test_el_supervisor_ve_al_dia_siguiente_a_quien_se_paso_de_comida(reloj):
    from test_auxiliares import avanza
    activa(); a = agente_http(); _inicia(a)
    a.post("/api/auxiliares/estado", json={"estado": "com"})
    pasa(reloj, a, 70)
    a.post("/api/auxiliares/estado", json={"estado": "on"})
    avanza(reloj, days=1)                                                            # al día siguiente
    r = _sup().get("/api/auxiliares/avisos").json()
    assert r["total_ahora"] == 0 and len(r["campanas"]) == 1
    x = r["campanas"][0]["excesos"][0]
    assert x["dia"] == "ayer" and x["estado"] == "com" and x["sobre"] >= 9 and not x["abierta"] and x["clave"].startswith(x["fecha"])
    avanza(reloj, days=1)
    assert _sup().get("/api/auxiliares/avisos").json()["campanas"] == []             # anteayer ya no se avisa


def test_el_supervisor_de_otra_campana_no_ve_lo_de_ayer(reloj, monkeypatch):
    from test_auxiliares import avanza
    activa(); a = agente_http(); _inicia(a)
    a.post("/api/auxiliares/estado", json={"estado": "com"})
    pasa(reloj, a, 70)
    a.post("/api/auxiliares/estado", json={"estado": "on"})
    avanza(reloj, days=1)
    monkeypatch.setenv("ASISTENCIA_RESTRINGIR_SUPERVISOR", "on")
    monkeypatch.setenv("ASISTENCIA_SUPERVISORES_CONEKTA", "rodrigo@example.com")
    monkeypatch.setenv("ASISTENCIA_SUPERVISORES_GETNET", "daniel@example.com")
    assert client("Supervisor", "daniel@example.com").get("/api/auxiliares/avisos").json()["campanas"] == []      # el de otra campaña
    assert client("Supervisor", "nadie@example.com").get("/api/auxiliares/avisos").json()["campanas"] == []       # uno sin campaña registrada
    assert len(client("Supervisor", "rodrigo@example.com").get("/api/auxiliares/avisos").json()["campanas"]) == 1  # el de Conekta sí


def test_el_dash_le_quita_al_supervisor_todo_lo_administrativo_de_la_campana():
    h = _leer("dashboard.html")
    i = h.index("function problemsFor(camp)")
    f = h[i:h.index("// Ronda #39 (09-sep-2026", i)]
    assert "=== 'Supervisor'" in f and "OPER" in f
    for admin in ("rentabilidad", "facturacion", "finanzas", "licencias", "plantilla"):
        assert admin + ": 1" not in f
    assert "window.__asRetN" in h and "Pendiente de retroalimentación por retardos" in h
