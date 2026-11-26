"""Auxiliares (checador Inovitz): estados del agente, Site con checada, latido y corte, lectura del supervisor y reglas."""
import datetime as dt
import json
import os

import pytest

from app.auxiliares import store as ax
from app.checadas import store as cstore
from test_asistencia import client, session_cookie  # noqa: F401
from test_guardia import PW, activa, agente_http, entorno, http  # noqa: F401  (entorno: fixture autouse)

NUM = "88514"
D0 = dt.datetime(2026, 11, 3, 15, 0)                      # martes 3-nov-2026 09:00 hora CDMX (UTC-6), en UTC sin zona


@pytest.fixture(autouse=True)
def reloj(monkeypatch, entorno):
    monkeypatch.setenv("AUXILIARES_HOME_EVIDENCIA", "0")             # estas pruebas son de los estados; la evidencia de Home está en test_auxiliares_home.py
    ax.reset_engines()
    t = {"v": D0}
    monkeypatch.setattr(ax, "ahora", lambda: t["v"])
    pd = os.environ["PERIOD_DATA_PATH"]
    with open(pd, "w", encoding="utf-8") as f:
        json.dump({"periods": {}, "agentes_numeros": [{"num": NUM, "nombre": "Ana María Pérez López", "activo": True}, {"num": "44591", "nombre": "Luis Gómez Ruiz", "activo": True}],
                   "agentes_horarios": [{"num": NUM, "nombre": "Ana María Pérez López", "entrada": "09:00", "salida": "18:00"},
                                        {"num": "44591", "nombre": "Luis Gómez Ruiz", "entrada": "13:00", "salida": "22:00"}]}, f)
    yield t
    ax.reset_engines()


def avanza(t, **k):
    t["v"] = t["v"] + dt.timedelta(**k)


def pasa(t, c, minutos):
    """Avanza el reloj como lo hace la pantalla abierta: un latido por minuto."""
    for _ in range(int(minutos)):
        avanza(t, minutes=1)
        c.post("/api/auxiliares/latido")


def _checada(minutos=537, fecha="2026-11-03", num=NUM):
    c = cstore.load_cache("conekta")
    c.setdefault("finde", {})[fecha] = {"last_id": 1, "p": {num: [minutos]}, "cerrado": False}
    cstore.save_cache("conekta", c)


def _inicia(c, modo="home"):
    r = c.post("/api/auxiliares/iniciar", json={"modo": modo})
    assert r.status_code == 200, r.text
    return r.json()


def _sup(perfil="Supervisor"):
    return client(perfil)


def test_home_recorrido_completo(reloj):
    activa(); c = agente_http()
    y = _inicia(c)
    assert y["estado"] == "on" and y["mod"] == "home" and y["segs"][0]["a"] == 540
    pasa(reloj, c, 180)
    r = c.post("/api/auxiliares/estado", json={"estado": "com"}).json()
    assert r["estado"] == "com" and r["desde"] == 720
    pasa(reloj, c, 50)
    r = c.post("/api/auxiliares/estado", json={"estado": "on"}).json()
    assert [g["s"] for g in r["segs"]] == ["on", "com", "on"] and r["comida_usada"] is True
    assert c.post("/api/auxiliares/estado", json={"estado": "com"}).status_code == 409          # la comida es una vez al día
    pasa(reloj, c, 120)
    r = c.post("/api/auxiliares/salir").json()
    assert r["estado"] == "off" and r["segs"][-1]["b"] == 12 * 60 + 50 + 120


def test_site_exige_la_checada_y_no_tiene_salida(reloj):
    activa(); c = agente_http()
    r = c.post("/api/auxiliares/iniciar", json={"modo": "ofi"})
    assert r.status_code == 409 and "checada" in r.json()["detail"]
    _checada(537)
    y = c.get("/api/auxiliares/yo").json()
    assert y["checada"] == "08:57"
    _inicia(c, "ofi")
    r = c.post("/api/auxiliares/salir")
    assert r.status_code == 409 and "checada" in r.json()["detail"]


def test_site_sin_exigir_checada_con_variable(reloj, monkeypatch):
    monkeypatch.setenv("AUXILIARES_SITE_EXIGE_CHECADA", "0")
    activa(); c = agente_http()
    assert _inicia(c, "ofi")["mod"] == "ofi"


def test_la_modalidad_del_dia_no_cambia_sola(reloj):
    activa(); c = agente_http()
    _inicia(c, "home")
    _checada(537)
    r = c.post("/api/auxiliares/iniciar", json={"modo": "ofi"})
    assert r.status_code == 409 and "Home" in r.json()["detail"]


def test_sin_iniciar_no_se_puede_cambiar_de_estado(reloj):
    activa(); c = agente_http()
    assert c.post("/api/auxiliares/estado", json={"estado": "per"}).status_code == 409
    assert c.post("/api/auxiliares/estado", json={"estado": "volar"}).status_code in (409, 422)


def test_problema_tecnico_lleva_nota(reloj):
    activa(); c = agente_http(); _inicia(c)
    pasa(reloj, c, 30)
    r = c.post("/api/auxiliares/estado", json={"estado": "tec", "nota": "Sin acceso a la VPN"}).json()
    assert r["estado"] == "tec" and r["nota"] == "Sin acceso a la VPN"
    h = _sup().get("/api/auxiliares/conekta/hoy").json()
    a = [x for x in h["agentes"] if x["num"] == NUM][0]
    assert a["nota"] == "Sin acceso a la VPN"


def test_sin_latido_el_tramo_se_corta_y_al_volver_queda_el_hueco(reloj):
    activa(); c = agente_http(); _inicia(c)
    pasa(reloj, c, 30)
    avanza(reloj, minutes=10)                                                   # 10 min sin latido: se cerró la pestaña
    h = _sup().get("/api/auxiliares/conekta/hoy").json()
    a = [x for x in h["agentes"] if x["num"] == NUM][0]
    assert a["segs"][-1]["b"] == 570                                            # cortado en el último latido (09:30)
    assert c.post("/api/auxiliares/latido").json()["abierta"] is True            # vuelve: abre otro tramo
    y = c.get("/api/auxiliares/yo").json()
    assert [g["s"] for g in y["segs"]] == ["on", "on"] and y["segs"][0]["b"] == 570 and y["segs"][1]["a"] == 580 and y["estado"] == "on"


def test_un_tramo_abierto_de_ayer_se_cierra_solo(reloj):
    activa(); c = agente_http(); _inicia(c)
    pasa(reloj, c, 120)                                                          # último latido 11:00
    avanza(reloj, days=1)
    y = c.get("/api/auxiliares/yo").json()
    assert y["segs"] == [] and y["estado"] is None
    ant = _sup().get("/api/auxiliares/conekta/dia", params={"fecha": "2026-11-03"}).json()
    a = [x for x in ant["agentes"] if x["num"] == NUM][0]
    assert a["segs"][0]["a"] == 540 and a["segs"][0]["b"] == 660


def test_el_supervisor_ve_la_plantilla_aunque_no_haya_entrado(reloj):
    activa(); c = agente_http(); _inicia(c)
    h = _sup().get("/api/auxiliares/conekta/hoy").json()
    assert h["activo"] and h["hoy"] == "2026-11-03" and h["ahora"] == 540
    nombres = {x["n"]: x for x in h["agentes"]}
    assert nombres["Ana María Pérez López"]["tu"] == "09:00–18:00" and nombres["Ana María Pérez López"]["segs"][0]["b"] is None
    assert nombres["Luis Gómez Ruiz"]["segs"] == [] and nombres["Luis Gómez Ruiz"]["tu"] == "13:00–22:00"
    assert "num" in nombres["Luis Gómez Ruiz"]


def test_mes_y_dia_y_validaciones(reloj):
    activa(); c = agente_http(); _inicia(c)
    pasa(reloj, c, 60); c.post("/api/auxiliares/estado", json={"estado": "per"})
    s = _sup("Dirección")
    m = s.get("/api/auxiliares/conekta/mes", params={"mes": "2026-11"}).json()
    assert "2026-11-03" in m["dias"] and m["dias"]["2026-11-03"][NUM]["segs"][1]["s"] == "per" and len(m["plantilla"]) == 2
    assert s.get("/api/auxiliares/conekta/dia", params={"fecha": "2026-11-09"}).status_code == 422             # el futuro no existe
    assert s.get("/api/auxiliares/conekta/dia", params={"fecha": "x"}).status_code == 422
    assert s.get("/api/auxiliares/conekta/mes", params={"mes": "2026-13"}).status_code == 422


def test_permisos(reloj):
    activa(); c = agente_http(); _inicia(c)
    assert c.get("/api/auxiliares/conekta/hoy").status_code == 403                  # el agente no ve al equipo
    assert http().get("/api/auxiliares/conekta/hoy").status_code == 401
    assert http().get("/api/auxiliares/yo").status_code == 401
    assert _sup().get("/api/auxiliares/otra/hoy").status_code == 404
    assert _sup().post("/api/auxiliares/estado", json={"estado": "on"}).status_code == 401      # el supervisor no marca estados de nadie


def test_pantallas_y_redireccion_del_agente(reloj):
    assert http().get("/auxiliares", follow_redirects=False).status_code in (302, 307)
    activa(); c = agente_http()
    r = c.get("/auxiliares")
    assert r.status_code == 200 and "Cambiar mi estado" in r.text and "/api/auxiliares/estado" in r.text
    assert c.get("/", follow_redirects=False).headers["location"] == "/auxiliares"


def test_dos_agentes_no_se_mezclan(reloj):
    activa(); activa("44591", "Luis Gomez")
    a = agente_http(); b = agente_http("44591")
    _inicia(a); _inicia(b)
    pasa(reloj, a, 20); a.post("/api/auxiliares/estado", json={"estado": "per"})
    b.post("/api/auxiliares/latido")
    assert b.get("/api/auxiliares/yo").json()["estado"] == "on" and a.get("/api/auxiliares/yo").json()["estado"] == "per"


def test_saludo_toma_el_primer_nombre_de_pila():
    from app.auxiliares.roster import primer_nombre as pn
    assert pn("Contreras Bazán Rodrigo Israel") == "Rodrigo" and pn("Santa Rosa Castro David") == "David" and pn("De la Cruz Pérez Juan Carlos") == "Juan"
    assert pn("Vega Ramirez Oscar") == "Oscar" and pn("Gómez Ana") == "Ana" and pn("Ana") == "Ana" and pn("") == ""


# ---------------------------------------------------------------- regla: primero se da de alta a la persona, después tiene usuario y marca
from app.guardias import agentes, cuentas  # noqa: E402
from test_bitacora import ALTA, JEREMY, amb, cliente  # noqa: E402,F401


def test_sin_alta_no_hay_usuario_y_con_el_alta_del_dashboard_todo_funciona(amb):
    """91000 no está en la hoja Agentes: no puede crear usuario. Jeremy lo da de alta en el dashboard; desde ese momento crea su usuario, entra y marca."""
    with pytest.raises(cuentas.CuentaError):
        cuentas.alta("91000", "Ana Maria Lopez Ruiz", PW)
    r = cliente("Dirección", JEREMY).post("/api/bitacora/cargas/confirmar", json={"modulo": "altas", "filas": [{**ALTA, "sal": "18:00"}]})
    assert r.status_code == 200, r.text
    cuentas.alta("91000", "Ana Maria Lopez Ruiz", PW); cuentas.aprobar("91000", "dir@x.com")      # el alta ya cruza con el catálogo
    c = agente_http("91000")
    y = c.get("/api/auxiliares/yo").json()
    assert y["nombre"] == "Lopez Ruiz Ana Maria" and y["saludo"] == "Ana" and y["turno"] == "09:00–18:00"
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home"}).status_code == 200
    h = _sup().get("/api/auxiliares/conekta/hoy").json()
    assert any(a["num"] == "91000" and a["tu"] == "09:00–18:00" for a in h["agentes"])             # el supervisor lo ve en la plantilla con el turno de su alta
    # deshacer el alta: la persona deja de existir para el sistema y ya no puede marcar aunque su cuenta siga activa
    lote = r.json()["lote"]
    assert cliente("Dirección", JEREMY).post(f"/api/bitacora/lotes/{lote}/deshacer").status_code == 200
    assert c.post("/api/auxiliares/estado", json={"estado": "per"}).status_code == 403
    assert c.get("/api/auxiliares/yo").status_code == 403


def test_una_baja_en_la_hoja_corta_el_marcaje_aunque_la_cuenta_siga_activa(reloj):
    activa(); c = agente_http(); _inicia(c)
    pd = os.environ["PERIOD_DATA_PATH"]
    d = json.load(open(pd, encoding="utf-8"))
    for n in d["agentes_numeros"]:
        if n["num"] == NUM:
            n["activo"] = False
    json.dump(d, open(pd, "w", encoding="utf-8"))
    r = c.post("/api/auxiliares/estado", json={"estado": "per"})
    assert r.status_code == 403 and "activo" in r.json()["detail"]
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home"}).status_code == 403


def test_quien_no_esta_en_la_hoja_no_marca(reloj):
    activa(); c = agente_http()
    pd = os.environ["PERIOD_DATA_PATH"]
    d = json.load(open(pd, encoding="utf-8"))
    d["agentes_numeros"] = [n for n in d["agentes_numeros"] if n["num"] != NUM]
    json.dump(d, open(pd, "w", encoding="utf-8"))
    r = c.post("/api/auxiliares/iniciar", json={"modo": "home"})
    assert r.status_code == 403 and "plantilla" in r.json()["detail"]


def test_un_servidor_sin_datos_de_plantilla_no_deja_fuera_a_nadie(reloj):
    activa(); c = agente_http()
    pd = os.environ["PERIOD_DATA_PATH"]
    json.dump({"periods": {}, "agentes_numeros": [], "agentes_horarios": []}, open(pd, "w", encoding="utf-8"))
    assert agentes.vigente(NUM) is None


def test_la_pantalla_del_agente_late_tambien_con_la_pestana_oculta():
    """El agente trabaja en otras pestañas: si la pantalla dejara de latir al ocultarse, a los 3 minutos el servidor la marcaría «Sin conexión».
    La pantalla manda el latido también en segundo plano (Worker + temporizador de respaldo) y uno inmediato al ocultarse y al volver."""
    html = (os_path_front() / "auxiliares.html").read_text(encoding="utf-8")
    assert "document.hidden||!Y" not in html                                   # ya no se salta el latido con la pestaña oculta
    assert "new Worker(" in html and "visibilitychange" in html and "'online'" in html and "pageshow" in html
    assert "setInterval(function(){latir(false)},30000)" in html                # respaldo con el temporizador normal
    assert 'id="a-gaps"' in html and "Tu pantalla estuvo sin conexión" in html                # y le avisa al agente cuándo hubo un corte (huecos entre tramos)
    assert 30 < GAP_SEG_MIN()                                                   # un latido cada 30 s deja un margen amplio frente al corte del servidor


def os_path_front():
    import pathlib
    return pathlib.Path(__file__).resolve().parents[1] / "app" / "frontend"


def GAP_SEG_MIN():
    return ax.GAP_SEG
