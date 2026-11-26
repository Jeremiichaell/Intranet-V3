"""Pruebas del registro de guardia de fin de semana: cuentas locales, entrada/salida con evidencia, y cómo llega al módulo de checadas."""
import base64
import datetime as dt
import json

import pytest
from starlette.testclient import TestClient

from app.checadas import mapping, store as cstore
from app.guardias import agentes, cuentas
from app.guardias import store as gstore
from app.main import app
from app.routers import dashboard as dash_mod
from test_asistencia import session_cookie

SAB = dt.datetime(2026, 10, 31, 15, 0)          # sábado 31-oct-2026 09:00 hora CDMX (UTC-6), en UTC sin zona
PID = lambda n: mapping.public_id("conekta", n)
FOTO = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff" + b"x" * 6000).decode()
EVID = {"foto": FOTO, "lat": 19.4326, "lon": -99.1332, "precision": 25}
PW = "Clave-Segura-77x"


@pytest.fixture(autouse=True)
def entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("EVIDENCIA_DB_URL", "sqlite:///" + str(tmp_path / "g.db"))
    gstore.reset_engines()
    pd = tmp_path / "period_data.json"
    pd.write_text(json.dumps({"periods": {}, "agentes_numeros": [
        {"num": "88514", "nombre": "Ana María Pérez López", "activo": True}, {"num": "44591", "nombre": "Luis Gómez Ruiz", "activo": True},
        {"num": "90001", "nombre": "Baja Persona Prueba", "activo": False}]}))
    monkeypatch.setenv("PERIOD_DATA_PATH", str(pd)); monkeypatch.setattr(dash_mod, "PERIOD_DATA_PATH", str(pd))
    from app.routers import guardia as gr
    gr._INTENTOS.clear()                                                  # el freno por número es de memoria: cada prueba parte limpio
    from app.guardias import agentes as _ag
    _ag._VIVA.update(ts=0.0, intento=0.0, datos=None, error=None, resultado=None)
    from app.guardias import retos as _rt
    monkeypatch.setattr(_rt, "ASINCRONO", False)                        # los correos de verificación salen en el mismo hilo para poder comprobarlos
    d = cstore.data_dir()
    import os, shutil
    for n in os.listdir(d):
        p = os.path.join(d, n)
        shutil.rmtree(p) if os.path.isdir(p) else os.unlink(p)
    yield
    gstore.reset_engines()


def http(cookie=None):
    c = TestClient(app, base_url="https://testserver")
    if cookie:
        c.cookies.set("session", cookie)
    return c


def activa(num="88514", nombre="Ana Perez", pw=PW):
    cuentas.alta(num, nombre, pw)
    cuentas.aprobar(num, "dir@x.com")


def agente_http(num="88514", pw=PW):
    c = http()
    r = c.post("/api/guardia/entrar", json={"num": num, "password": pw})
    assert r.status_code == 200, r.text
    return c


def a_sabado(monkeypatch, t=SAB):
    monkeypatch.setattr(gstore, "ahora", lambda: t)


# ---------------------------------------------------------------- cuentas
def test_politica_de_contrasena():
    for malo in ("corta1A", "sinmayuscula123", "SINMINUSCULA123", "SinNumeroAquiXx", "Ana88514abcDEF"):
        with pytest.raises(cuentas.CuentaError):
            cuentas.valida_politica(malo, "88514", "Ana María Pérez López")
    assert cuentas.valida_politica(PW, "88514", "Ana María Pérez López") == PW
    assert cuentas.valida_politica(cuentas.temporal(), "1", "x")


def test_alta_valida_contra_la_hoja():
    for num, nombre in (("00000", "Ana Perez"), ("88514", "Luis Gomez"), ("88514", "Ana"), ("90001", "Baja Persona")):
        with pytest.raises(cuentas.CuentaError):
            cuentas.alta(num, nombre, PW)
    assert cuentas.alta("88514", "ana PEREZ lopez", PW)["estado"] == "pendiente"
    with pytest.raises(cuentas.CuentaError) as e:
        cuentas.alta("88514", "Ana Perez", PW)
    assert e.value.status == 409


def test_personal_administrativo_no_puede_darse_de_alta(tmp_path, monkeypatch):
    import os
    pd = tmp_path / "pd2.json"
    pd.write_text(json.dumps({"periods": {}, "agentes_numeros": [{"num": "1", "nombre": "Ramses Rangel Sánchez", "activo": True}]}))
    monkeypatch.setenv("PERIOD_DATA_PATH", str(pd))
    with pytest.raises(cuentas.CuentaError):
        cuentas.alta("1", "Ramses Rangel Sanchez", PW)


def test_pendiente_no_entra_y_aprobada_si():
    cuentas.alta("88514", "Ana Perez", PW)
    with pytest.raises(cuentas.CuentaError) as e:
        cuentas.entrar("88514", PW)
    assert e.value.status == 403
    cuentas.aprobar("88514", "dir@x.com")
    assert cuentas.entrar("88514", PW)["nombre"] == "Ana María Pérez López"


def test_sin_bloqueo_por_intentos_y_restablecer_de_direccion():
    """Olvidar la contraseña ya no deja a nadie fuera: ni bloqueo temporal ni duro; desde el 5.º fallo se le ofrece restablecerla."""
    activa()
    ahora = gstore.ahora()
    for i in range(1, 13):
        with pytest.raises(cuentas.CuentaError) as e:
            cuentas.entrar("88514", "mal", now=ahora)
        assert e.value.status == 401 and e.value.restablecer == (i >= cuentas.AVISO_RESET_TRAS)
    assert cuentas.entrar("88514", PW, now=ahora)["num"] == "88514"      # la buena entra al momento, sin esperar y sin importar cuántas falló
    tmp = cuentas.restablecer("88514", "dir@x.com")                      # la temporal de Dirección sigue existiendo
    r = cuentas.entrar("88514", tmp)
    assert r["debe_cambiar"] is True
    cuentas.cambiar("88514", tmp, "Otra-Clave-Nueva9")
    assert cuentas.entrar("88514", "Otra-Clave-Nueva9")["debe_cambiar"] is False
    with pytest.raises(cuentas.CuentaError):
        cuentas.entrar("88514", tmp)


def test_olvide_mi_contrasena_la_pide_el_agente_y_la_aprueba_direccion():
    activa()
    for _ in range(6):
        with pytest.raises(cuentas.CuentaError):
            cuentas.entrar("88514", "mal")
    with pytest.raises(cuentas.CuentaError) as e:                         # datos que no coinciden: no se guarda nada
        cuentas.solicitar_reset("88514", "Otra Persona", "Nueva-Clave-Segura7")
    assert e.value.status == 400
    with pytest.raises(cuentas.CuentaError):                              # la política de contraseñas es la de siempre
        cuentas.solicitar_reset("88514", "Ana María Pérez López", "corta")
    cuentas.solicitar_reset("88514", "Ana María Pérez López", "Nueva-Clave-Segura7")
    assert [c["reset_solicitado"] is not None for c in cuentas.lista()] == [True]
    assert cuentas.entrar("88514", PW)["num"] == "88514"                  # la anterior sigue valiendo: nadie queda fuera por una solicitud ajena
    with pytest.raises(cuentas.CuentaError):
        cuentas.entrar("88514", "Nueva-Clave-Segura7")                    # y la nueva no sirve hasta que Dirección la apruebe
    cuentas.aprobar_reset("88514", "dir@x.com")
    r = cuentas.entrar("88514", "Nueva-Clave-Segura7")
    assert r["debe_cambiar"] is False
    with pytest.raises(cuentas.CuentaError):
        cuentas.entrar("88514", PW)
    assert cuentas.lista()[0]["reset_solicitado"] is None
    with pytest.raises(cuentas.CuentaError) as e:
        cuentas.aprobar_reset("88514", "dir@x.com")                       # ya no hay solicitud
    assert e.value.status == 409
    cuentas.solicitar_reset("88514", "Ana María Pérez López", "Otra-Clave-Segura8")
    cuentas.rechazar_reset("88514")
    assert cuentas.lista()[0]["reset_solicitado"] is None and cuentas.entrar("88514", "Nueva-Clave-Segura7")["num"] == "88514"


def test_olvide_por_http_y_pantalla_de_accesos():
    activa()
    c = http()
    for i in range(1, 7):
        r = c.post("/api/guardia/entrar", json={"num": "88514", "password": "mal"})
        assert r.status_code == 401
        assert bool(r.json().get("restablecer")) == (i >= 5)              # desde el 5.º fallo la pantalla ofrece restablecer
    assert c.post("/api/guardia/olvide", json={"num": "88514", "nombre": "Ana María Pérez López", "password": "Nueva-Clave-Segura7"}).json()["estado"] == "en_revision"
    assert c.post("/api/guardia/olvide", json={"num": "88514", "nombre": "Nadie Conocido", "password": "Nueva-Clave-Segura7"}).status_code == 400
    d = TestClient(app, base_url="https://testserver")                    # Dirección
    d.cookies.set("session", session_cookie("dir@x.com", "Dirección"))
    lista = d.get("/api/guardia/admin/cuentas").json()["cuentas"]
    assert lista[0]["campana"] == "Conekta" and lista[0]["reset_solicitado"]
    assert d.post("/api/guardia/admin/aprobar_reset", json={"num": "88514"}).json()["cuentas"][0]["reset_solicitado"] is None
    assert http().post("/api/guardia/entrar", json={"num": "88514", "password": "Nueva-Clave-Segura7"}).status_code == 200
    assert c.post("/api/guardia/admin/aprobar_reset", json={"num": "88514"}).status_code in (401, 403)      # un agente no aprueba nada
    r = d.get("/accesos-agentes", follow_redirects=False)                  # no hay pantalla aparte: el enlace viejo abre el cuadro del dashboard
    assert r.status_code in (302, 307) and r.headers["location"] == "/#accesos"


def test_la_contrasena_no_se_guarda_en_claro():
    activa()
    with gstore.sesion() as s:
        h = s.get(gstore.Cuenta, "88514").pass_hash
    assert PW not in h and h.startswith("scrypt$")


def test_error_generico_no_revela_si_existe():
    activa()
    msgs = set()
    for num in ("88514", "12345"):
        with pytest.raises(cuentas.CuentaError) as e:
            cuentas.entrar(num, "incorrecta")
        msgs.add(str(e.value))
    assert len(msgs) == 1


# ---------------------------------------------------------------- perfil Agente: solo su pantalla
def test_agente_no_ve_nada_del_dashboard():
    activa()
    c = agente_http()
    for ruta in ("/api/period-data", "/api/checadas/conekta", "/api/asistencia/conekta"):
        assert c.get(ruta).status_code == 403, ruta
    r = c.get("/", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/auxiliares"
    assert c.get("/accesos-agentes").status_code == 403
    assert c.post("/api/guardia/admin/aprobar", json={"num": "88514"}).status_code == 403


def test_sin_sesion_y_baja_corta_la_sesion():
    assert http().get("/api/guardia/estado").status_code == 401
    activa()
    c = agente_http()
    assert c.get("/api/guardia/estado").status_code == 200
    cuentas.dar_de_baja("88514")
    assert c.get("/api/guardia/estado").status_code == 401


# ---------------------------------------------------------------- entrada / salida
def test_solo_fines_de_semana(monkeypatch):
    activa()
    c = agente_http()
    a_sabado(monkeypatch, dt.datetime(2026, 10, 27, 15, 0))              # martes
    assert c.get("/api/guardia/estado").json()["fin_de_semana"] is False
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 409


def test_modo_prueba_habilita_entre_semana(monkeypatch):
    activa()
    c = agente_http()
    miercoles = dt.datetime(2026, 10, 28, 15, 0)
    a_sabado(monkeypatch, miercoles)
    assert c.get("/api/guardia/estado").json()["modo_prueba"] is False
    monkeypatch.setenv("GUARDIA_PRUEBA_TODOS_LOS_DIAS", "1")
    e = c.get("/api/guardia/estado").json()
    assert e["fin_de_semana"] is True and e["modo_prueba"] is True
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200
    for h in range(1, 9):
        a_sabado(monkeypatch, miercoles + dt.timedelta(hours=h)); c.post("/api/guardia/latido")
    a_sabado(monkeypatch, miercoles + dt.timedelta(hours=9))
    assert c.post("/api/guardia/salida", json=EVID).status_code == 200
    r = _supervisor().get("/api/checadas/conekta").json()                                   # el supervisor la ve y la puede autorizar
    d = next(a for a in r["agentes"] if a["num"] == PID("88514"))["dias"]["2026-10-28"]
    assert d["g"] == 1 and d["gj"] == 1 and d["j"] == 9 * 60 and d["x"] == 0
    monkeypatch.delenv("GUARDIA_PRUEBA_TODOS_LOS_DIAS")
    assert c.get("/api/guardia/estado").json()["fin_de_semana"] is False


def test_cuenta_demo_registra_cualquier_dia_y_sustituye_el_biometrico(monkeypatch):
    activa(); activa("44591", "Luis Gomez")
    miercoles = dt.datetime(2026, 10, 28, 15, 0)
    a_sabado(monkeypatch, miercoles)
    monkeypatch.setenv("GUARDIA_DEMO_NUMS", "88514")
    demo, otro = agente_http("88514"), agente_http("44591")
    cstore.save_cache("conekta", {"days": {"88514": {"2026-10-28": {"e": 10 * 60 + 5, "s": 19 * 60, "j": 535, "r": 65, "sa": 0, "x": 20, "i": []}}}, "names": {"88514": "Ana María Pérez López"}})
    antes = next(a for a in _supervisor().get("/api/checadas/conekta").json()["agentes"] if a["num"] == PID("88514"))["dias"]["2026-10-28"]
    assert antes["e"] == 10 * 60 + 5 and "g" not in antes                                 # antes de registrar se ve lo del biométrico
    e = demo.get("/api/guardia/estado").json()
    assert e["demo"] is True and e["fin_de_semana"] is True and e["modo_prueba"] is False
    eo = otro.get("/api/guardia/estado").json()
    assert eo["demo"] is False and eo["fin_de_semana"] is False                         # los demás agentes siguen sin poder registrar entre semana
    assert otro.post("/api/guardia/entrada", json=EVID).status_code == 409
    assert demo.post("/api/guardia/entrada", json=EVID).status_code == 200
    for h in range(1, 9):
        a_sabado(monkeypatch, miercoles + dt.timedelta(hours=h)); demo.post("/api/guardia/latido")
    a_sabado(monkeypatch, miercoles + dt.timedelta(hours=9))
    assert demo.post("/api/guardia/salida", json=EVID).status_code == 200
    r = _supervisor().get("/api/checadas/conekta").json()
    d = next(a for a in r["agentes"] if a["num"] == PID("88514"))["dias"]["2026-10-28"]
    assert d["e"] == 9 * 60 and d["s"] == 18 * 60                                      # entrada/salida del registro (15:00 y 24:00 UTC = 09:00 y 18:00 CDMX)
    assert d["g"] == 1 and d["gd"] == 1 and d["gj"] == 1 and d["x"] == 0 and d["r"] == 0
    monkeypatch.delenv("GUARDIA_DEMO_NUMS")
    assert demo.get("/api/guardia/estado").json()["fin_de_semana"] is False


def test_ya_no_hay_cuenta_demo_por_omision_y_la_demo_puntual_puede_repetir(monkeypatch):
    monkeypatch.delenv("GUARDIA_DEMO_NUMS", raising=False)
    assert gstore.demo_nums() == set() and not gstore.es_demo("91304")                    # 3-nov-2026: en producción no hay cuenta de demostración
    monkeypatch.setenv("GUARDIA_DEMO_NUMS", "ninguno")
    assert gstore.demo_nums() == set()
    monkeypatch.setenv("GUARDIA_DEMO_NUMS", "91304")                                      # demostración puntual: se enciende a propósito
    assert gstore.demo_nums() == {"91304"}
    pd = __import__("os").environ["PERIOD_DATA_PATH"]
    d = json.loads(open(pd).read()); d["agentes_numeros"].append({"num": "91304", "nombre": "Jeremy Michael Resendiz Nava", "activo": True}); open(pd, "w").write(json.dumps(d))
    activa("91304", "Jeremy Michael Resendiz Nava")
    monkeypatch.setenv("GUARDIA_DEMO_NUMS", "91304")
    miercoles = dt.datetime(2026, 10, 28, 15, 0)
    a_sabado(monkeypatch, miercoles)
    c = agente_http("91304")
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200
    a_sabado(monkeypatch, miercoles + dt.timedelta(minutes=30)); c.post("/api/guardia/latido")
    assert c.post("/api/guardia/salida", json=EVID).status_code == 200
    a_sabado(monkeypatch, miercoles + dt.timedelta(hours=2))
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200                # repetir la demo: la nueva entrada reinicia el día
    e = c.get("/api/guardia/estado").json()
    assert e["estado"] == "en_turno" and e["entrada"] == "11:00" and e["demo"] is True
    otro = activa("44591", "Luis Gomez"); assert agente_http("44591").post("/api/guardia/entrada", json=EVID).status_code == 409   # nadie más


def test_el_freno_es_por_numero_y_no_por_ip(monkeypatch):
    from app.routers import guardia as gr
    gr._INTENTOS.clear()
    activa(); activa("44591", "Luis Gomez")
    c = http()                                                           # misma "IP" para todos: el freno no debe mezclar números
    for _ in range(gr.LIMITES["entrar"]):
        assert c.post("/api/guardia/entrar", json={"num": "88514", "password": "mal"}).status_code in (401, 429)
    assert c.post("/api/guardia/entrar", json={"num": "88514", "password": "mal"}).status_code == 429
    assert c.post("/api/guardia/entrar", json={"num": "99999", "password": "mal"}).status_code == 401      # otro número, sin freno
    assert c.post("/api/guardia/entrar", json={"num": "44591", "password": PW}).status_code == 200         # un agente legítimo entra igual
    gr._INTENTOS.clear()
    for _ in range(gr.LIMITES["alta"]):
        c.post("/api/guardia/alta", json={"num": "90001", "nombre": "x y", "password": PW})
    assert c.post("/api/guardia/alta", json={"num": "90001", "nombre": "x y", "password": PW}).status_code == 429
    gr._INTENTOS.clear()


def test_la_ip_no_se_guarda_como_evidencia(monkeypatch):
    activa(); a_sabado(monkeypatch)
    c = agente_http()
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200
    with gstore.sesion() as s:
        assert [e.ip for e in s.query(gstore.Evidencia).all()] == [None]


def test_evidencia_obligatoria(monkeypatch):
    activa(); a_sabado(monkeypatch)
    c = agente_http()
    assert c.post("/api/guardia/entrada", json=dict(EVID, foto="data:image/jpeg;base64,AAAA" + "A" * 200)).status_code == 400
    assert c.post("/api/guardia/entrada", json=dict(EVID, lat=0, lon=0)).status_code == 400
    assert c.post("/api/guardia/entrada", json={"lat": 19.4, "lon": -99.1}).status_code == 422
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200


def test_jornada_completa_y_horas(monkeypatch):
    activa(); a_sabado(monkeypatch)
    c = agente_http()
    r = c.post("/api/guardia/entrada", json=EVID).json()
    assert r["estado"] == "en_turno" and r["entrada"] == "09:00" and r["evidencia"]["entrada"] == [True, True]
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 409          # una sola entrada al día
    for h in range(1, 10):                                                       # latidos cada hora hasta las 18:00 local
        a_sabado(monkeypatch, SAB + dt.timedelta(hours=h)); c.post("/api/guardia/latido")
    a_sabado(monkeypatch, SAB + dt.timedelta(hours=9, minutes=30))               # 18:30 local
    assert c.post("/api/guardia/latido").json()["estado"] == "en_turno"
    r = c.post("/api/guardia/salida", json=EVID).json()
    assert r["estado"] == "cerrado" and r["salida"] == "18:30" and r["minutos"] == 9 * 60 + 30 - 60
    assert c.post("/api/guardia/salida", json=EVID).status_code == 409
    assert "foto" not in json.dumps(r)                                           # la foto no sale nunca


def test_sin_cierre_la_salida_es_el_ultimo_latido(monkeypatch):
    activa(); a_sabado(monkeypatch)
    c = agente_http()
    c.post("/api/guardia/entrada", json=EVID)
    for h in range(1, 5):
        a_sabado(monkeypatch, SAB + dt.timedelta(hours=h)); c.post("/api/guardia/latido")  # último latido 13:00
    a_sabado(monkeypatch, SAB + dt.timedelta(hours=7))                          # nunca más latió (3 h sin latidos)
    r = c.get("/api/guardia/estado").json()
    assert r["estado"] == "vencida" and r["salida"] == "13:00" and r["minutos"] == 4 * 60 - 60
    assert c.post("/api/guardia/salida", json=EVID).status_code == 409                      # ya no se puede cerrar a mano: la revisa el supervisor


def test_hueco_de_comida_si_reanuda(monkeypatch):
    activa(); a_sabado(monkeypatch)
    c = agente_http()
    c.post("/api/guardia/entrada", json=EVID)
    a_sabado(monkeypatch, SAB + dt.timedelta(hours=1, minutes=45))                          # 105 min sin latidos (equipo suspendido): todavía se reanuda
    assert c.post("/api/guardia/latido").json()["estado"] == "en_turno"


# ---------------------------------------------------------------- llega al dashboard
def _supervisor():
    return http(session_cookie())


def _guardia_del_dia(monkeypatch, num="88514", horas=9):
    activa(num, {"88514": "Ana Perez", "44591": "Luis Gomez"}[num])
    a_sabado(monkeypatch)
    c = agente_http(num)
    c.post("/api/guardia/entrada", json=EVID)
    for h in range(1, horas):
        a_sabado(monkeypatch, SAB + dt.timedelta(hours=h)); c.post("/api/guardia/latido")
    a_sabado(monkeypatch, SAB + dt.timedelta(hours=horas))
    assert c.post("/api/guardia/salida", json=EVID).status_code == 200


def test_la_guardia_de_conekta_es_jornada_no_extra(monkeypatch):
    _guardia_del_dia(monkeypatch)
    sup = _supervisor()
    r = sup.get("/api/checadas/conekta").json()
    ag = next(a for a in r["agentes"] if a["num"] == PID("88514"))
    d = ag["dias"]["2026-10-31"]
    assert d["g"] == 1 and d["gj"] == 1 and d["e"] == 540 and d["s"] == 1080 and d["j"] == 9 * 60      # 9 h en sitio = 8 h laboradas, cuentan como jornada
    assert d["x"] == 0 and d["xs"] == "guardia" and d["gev"] == {"e": 1, "s": 1} and "aut" not in d    # no es extra: nada que autorizar
    assert r["semanales"] == []


def test_la_guardia_de_otra_campana_pasa_por_autorizacion(monkeypatch):
    monkeypatch.setenv("GUARDIA_REGLAS", "conekta:extra")                 # la regla se puede cambiar por campaña
    _guardia_del_dia(monkeypatch)
    sup = _supervisor()
    r = sup.get("/api/checadas/conekta").json()
    ag = next(a for a in r["agentes"] if a["num"] == PID("88514"))
    d = ag["dias"]["2026-10-31"]
    assert d["g"] == 1 and "gj" not in d and d["x"] == 8 * 60 and d["xs"] == "guardia" and "aut" not in d
    assert r["semanales"] == []                                                              # no se mezcla con dobles/triples de entre semana
    r = sup.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": "2026-10-31", "estado": "ok"}]}).json()
    assert next(a for a in r["agentes"] if a["num"] == PID("88514"))["dias"]["2026-10-31"]["aut"] == "ok"


def test_una_guardia_no_enciende_el_calculo_de_rh(monkeypatch):
    _guardia_del_dia(monkeypatch)
    assert mapping.rh_extra_activo(_supervisor().app and {"days": {"88514": {"2026-10-31": {"g": 1, "x": 480, "i": []}}}, "semanales": []}) is False


def test_correccion_del_supervisor_reabre_la_autorizacion(monkeypatch):
    monkeypatch.setenv("GUARDIA_REGLAS", "conekta:extra")
    _guardia_del_dia(monkeypatch)
    sup = _supervisor()
    sup.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": "2026-10-31", "estado": "ok"}]})
    r = sup.post("/api/checadas/conekta/guardia/corregir", json={"num": PID("88514"), "fecha": "2026-10-31", "salida": "17:00"})
    assert r.status_code == 200
    d = next(a for a in r.json()["agentes"] if a["num"] == PID("88514"))["dias"]["2026-10-31"]
    assert d["s"] == 1020 and d["x"] == 7 * 60 and d["gcor"] == 1 and "aut" not in d and d.get("aut_old") is True
    assert sup.post("/api/checadas/conekta/guardia/corregir", json={"num": PID("88514"), "fecha": "2026-10-31", "entrada": "18:00"}).status_code == 400
    assert sup.post("/api/checadas/conekta/guardia/corregir", json={"num": PID("88514"), "fecha": "2026-11-01", "salida": "17:00"}).status_code == 404


def test_el_registro_sube_la_version_para_el_polling(monkeypatch):
    activa(); a_sabado(monkeypatch)
    v0 = cstore.version("conekta")
    agente_http().post("/api/guardia/entrada", json=EVID)
    assert cstore.version("conekta") > v0


def test_supervisor_no_puede_corregir_a_quien_no_es_de_la_campana(monkeypatch):
    _guardia_del_dia(monkeypatch)
    assert _supervisor().post("/api/checadas/conekta/guardia/corregir", json={"num": "eabcdef", "fecha": "2026-10-31", "salida": "17:00"}).status_code == 400


# ---------------------------------------------------------------- administración (solo Dirección)
def test_admin_solo_direccion():
    cuentas.alta("88514", "Ana Perez", PW)
    assert http(session_cookie(perfil="Supervisor")).get("/api/guardia/admin/cuentas").status_code == 403
    assert http().get("/api/guardia/admin/cuentas").status_code == 401
    d = http(session_cookie(correo="dir@x.com", perfil="Dirección"))
    assert d.get("/api/guardia/admin/cuentas").json()["cuentas"][0]["estado"] == "pendiente"
    r = d.post("/api/guardia/admin/aprobar", json={"num": "88514"}).json()
    assert r["cuentas"][0]["estado"] == "activa"
    t = d.post("/api/guardia/admin/restablecer", json={"num": "88514"}).json()
    assert t["temporal"] and t["cuentas"][0]["debe_cambiar"] is True
    assert "pass_hash" not in json.dumps(t)


# ---------------------------------------------------------------- marca "Guardia" del supervisor
def test_marca_guardia_solo_fin_de_semana():
    from app.asistencia import store as astore
    astore.clear("prueba_g", "t")
    astore.apply_incidencia("prueba_g", "sup@x.com", ["Ana Perez"], "2026-10-31", "2026-11-01", "G")          # sábado y domingo: sí
    with pytest.raises(ValueError):
        astore.apply_incidencia("prueba_g", "sup@x.com", ["Ana Perez"], "2026-10-30", "2026-10-31", "G")      # incluye viernes: no
    ds = astore.load("prueba_g")
    assert ds["agents"][0]["days"]["2026-10-31"] == "G"


def test_direccion_borra_un_registro_de_guardia_y_el_dia_vuelve_al_biometrico(monkeypatch):
    _guardia_del_dia(monkeypatch)
    cuerpo = {"num": PID("88514"), "fecha": "2026-10-31"}
    assert _supervisor().post("/api/checadas/conekta/guardia/eliminar", json=cuerpo).status_code == 403      # el supervisor corrige, no borra
    dir_ = http(session_cookie(perfil="Dirección"))
    r = dir_.post("/api/checadas/conekta/guardia/eliminar", json=cuerpo)
    assert r.status_code == 200, r.text
    ag = next((a for a in r.json()["agentes"] if a["num"] == PID("88514")), None)
    assert ag is None or "2026-10-31" not in ag["dias"]
    with gstore.sesion() as s:
        assert s.query(gstore.Registro).count() == 0 and s.query(gstore.Evidencia).count() == 0
    assert dir_.post("/api/checadas/conekta/guardia/eliminar", json=cuerpo).status_code == 404


def test_eliminar_cuenta_borra_tambien_sus_registros(monkeypatch):
    _guardia_del_dia(monkeypatch)
    activa("44591", "Luis Gomez")
    assert cuentas.eliminar("88514") == {"registros": 1}
    assert cuentas.estado_de("88514") is None and cuentas.estado_de("44591")["estado"] == "activa"
    with gstore.sesion() as s:
        assert s.query(gstore.Registro).count() == 0 and s.query(gstore.Evidencia).count() == 0
    cuentas.alta("88514", "Ana Perez", PW)                               # el número queda libre para que la persona real se registre


def test_el_alta_lee_la_bitacora_en_vivo_si_la_persona_es_nueva(monkeypatch):
    from app.guardias import agentes as ag
    ag._VIVA.update(ts=0.0, intento=0.0, datos=None)
    assert agentes.buscar("77001") is None
    llamadas = []
    def descarga():
        llamadas.append(1)
        return {"77001": {"nombre": "Jeremy Resendiz Prueba", "activo": True}}
    monkeypatch.setattr(ag, "_descarga_hoja", descarga)
    r = cuentas.alta("77001", "Jeremy Resendiz", PW)                      # no estaba en period_data.json: se lee la bitácora al momento
    assert r["estado"] == "pendiente" and len(llamadas) == 1
    assert "77001" in mapping.conekta_nums()                              # y el módulo de checadas ya la reconoce
    with pytest.raises(cuentas.CuentaError):                              # un número que no existe ni en vivo sigue rechazándose
        cuentas.alta("55555", "Nadie Existe", PW)
    with pytest.raises(cuentas.CuentaError):                              # y no se vuelve a descargar antes de un minuto
        cuentas.alta("55556", "Nadie Existe", PW)
    assert len(llamadas) == 1
    ag._VIVA.update(ts=0.0, intento=0.0, datos=None)


def test_si_la_lectura_en_vivo_falla_el_alta_sigue_con_la_hoja_programada(monkeypatch):
    from app.guardias import agentes as ag
    ag._VIVA.update(ts=0.0, intento=0.0, datos=None)
    def falla():
        raise RuntimeError("sin red")
    monkeypatch.setattr(ag, "_descarga_hoja", falla)
    assert cuentas.alta("88514", "Ana Perez", PW)["estado"] == "pendiente"      # está en la hoja programada: no necesita la lectura en vivo
    with pytest.raises(cuentas.CuentaError):
        cuentas.alta("77002", "Alguien Nuevo", PW)
    ag._VIVA.update(ts=0.0, intento=0.0, datos=None)


def test_la_correccion_del_nombre_en_la_bitacora_gana_sobre_la_hoja_programada(monkeypatch):
    from app.guardias import agentes as ag
    pd = __import__("os").environ["PERIOD_DATA_PATH"]
    d = json.loads(open(pd).read()); d["agentes_numeros"].append({"num": "91304", "nombre": "Jeremy Michael Resendis Nava", "activo": True}); open(pd, "w").write(json.dumps(d))
    monkeypatch.setattr(ag, "_descarga_hoja", lambda: {"91304": {"nombre": "Jeremy Michael Resendiz Nava", "activo": True}})
    r = cuentas.alta("91304", "Jeremy Michael Resendiz Nava", PW)                     # la hoja programada aún dice "Resendis": se lee en vivo y se usa la corregida
    assert r["nombre"] == "Jeremy Michael Resendiz Nava"
    assert mapping.conekta_nums()["91304"] == "Jeremy Michael Resendiz Nava"            # y el dash ya muestra el nombre corregido


def test_si_no_se_puede_leer_la_bitacora_el_mensaje_lo_dice(monkeypatch):
    from app.guardias import agentes as ag
    def falla():
        raise RuntimeError("401 sin permiso")
    monkeypatch.setattr(ag, "_descarga_hoja", falla)
    with pytest.raises(cuentas.CuentaError) as e:
        cuentas.alta("77003", "Alguien Nuevo", PW)
    assert "No se pudo consultar la bitácora" in str(e.value)
    assert "RuntimeError" in (ag.estado_lectura()["error"] or "")
    with pytest.raises(cuentas.CuentaError) as e2:                                      # segundo intento dentro del minuto: pide esperar
        cuentas.alta("77003", "Alguien Nuevo", PW)
    assert "espera un minuto" in str(e2.value)


def test_direccion_puede_releer_la_bitacora_y_ver_el_estado(monkeypatch):
    from app.guardias import agentes as ag
    monkeypatch.setattr(ag, "_descarga_hoja", lambda: {"77004": {"nombre": "Persona Nueva Prueba", "activo": True}})
    dir_ = http(session_cookie(perfil="Dirección"))
    r = dir_.post("/api/guardia/admin/releer").json()
    assert r["ok"] is True and r["bitacora"]["ultimo"] == "ok" and r["bitacora"]["filas"] == 1
    assert dir_.get("/api/guardia/admin/cuentas").json()["bitacora"]["ultimo"] == "ok"
    assert _supervisor().post("/api/guardia/admin/releer").status_code in (401, 403)


# ---------------------------------------------------------------- verificación aleatoria (2 retos por jornada)
def _correos(monkeypatch):
    from app.notify import mailer
    enviados = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, html=None: (enviados.append({"to": to, "subject": subject, "text": text}) or (True, "graph")))
    return enviados


def _entra(monkeypatch, num="88514", nombre="Ana Perez"):
    activa(num, nombre)
    a_sabado(monkeypatch)
    c = agente_http(num)
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200
    return c


def _en(monkeypatch, c, minutos):
    """Avanza el reloj hasta `minutos` desde la entrada, con un latido cada 5 minutos (la pestaña abierta); devuelve la respuesta del último."""
    t0 = getattr(c, "_t", 0)
    for t in list(range(t0 + 5, minutos, 5)) + [minutos]:
        a_sabado(monkeypatch, SAB + dt.timedelta(minutes=t))
        r = c.post("/api/guardia/latido").json()
    c._t = minutos
    return r


def test_los_retos_caen_en_su_franja_y_son_siempre_los_mismos():
    from app.guardias import retos
    ent = dt.datetime(2026, 10, 31, 15, 0)
    a = [retos.momento("88514", "2026-10-31", k, ent) for k in (1, 2)]
    assert a == [retos.momento("88514", "2026-10-31", k, ent) for k in (1, 2)]
    for k, t in zip((1, 2), a):
        lo, hi = retos.BANDAS[k]
        assert ent + dt.timedelta(minutes=lo) <= t <= ent + dt.timedelta(minutes=hi)
    assert a != [retos.momento("44591", "2026-10-31", k, ent) for k in (1, 2)]               # distintos agentes: distintas horas


def test_el_agente_recibe_el_reto_responde_y_queda_bien(monkeypatch):
    from app.guardias import retos
    correos = _correos(monkeypatch)
    c = _entra(monkeypatch)
    due1 = retos.momento("88514", "2026-10-31", 1, SAB)
    antes = int((due1 - SAB).total_seconds() // 60) - 1
    assert _en(monkeypatch, c, antes)["reto"] is None                                            # todavía no toca
    e = _en(monkeypatch, c, antes + 2)
    assert e["reto"] and e["reto"]["k"] == 1 and e["reto"]["seg"] > 0
    assert c.post("/api/guardia/reto", json=EVID).status_code == 200                              # misma ubicación que la entrada
    assert c.get("/api/guardia/estado").json()["reto"] is None
    assert correos == []                                                                          # todo en orden: no se avisa a nadie
    assert c.post("/api/guardia/reto", json=EVID).status_code == 409                              # ya no hay nada pendiente
    d = next(a for a in _supervisor().get("/api/checadas/conekta").json()["agentes"] if a["num"] == PID("88514"))["dias"]["2026-10-31"]
    assert d["gret"]["ok"] == 1 and d["gret"]["lejos"] == 0 and d["gret"]["sr"] == 0


def test_ubicacion_diferente_manda_correo_sin_coordenadas(monkeypatch):
    from app.guardias import retos
    correos = _correos(monkeypatch)
    c = _entra(monkeypatch)
    due1 = retos.momento("88514", "2026-10-31", 1, SAB)
    m = int((due1 - SAB).total_seconds() // 60) + 1
    assert _en(monkeypatch, c, m)["reto"]
    lejos = dict(EVID, lat=EVID["lat"] + 0.05)                                                    # ~5.5 km al norte
    assert c.post("/api/guardia/reto", json=lejos).status_code == 200
    assert len(correos) == 1 and "otra ubicación" in correos[0]["subject"]
    assert "Ana" in correos[0]["subject"] and "88514" in correos[0]["subject"]
    assert "19.4" not in correos[0]["text"] and "-99.1" not in correos[0]["text"]               # sin coordenadas
    d = next(a for a in _supervisor().get("/api/checadas/conekta").json()["agentes"] if a["num"] == PID("88514"))["dias"]["2026-10-31"]
    assert d["gret"]["lejos"] == 1


def test_una_diferencia_pequena_no_avisa(monkeypatch):
    from app.guardias import retos
    correos = _correos(monkeypatch)
    c = _entra(monkeypatch)
    due1 = retos.momento("88514", "2026-10-31", 1, SAB)
    _en(monkeypatch, c, int((due1 - SAB).total_seconds() // 60) + 1)
    assert c.post("/api/guardia/reto", json=dict(EVID, lat=EVID["lat"] + 0.002)).status_code == 200   # ~220 m: dentro de los 500 m
    assert correos == []


def test_sin_respuesta_marca_y_avisa_una_sola_vez(monkeypatch):
    from app.guardias import retos
    correos = _correos(monkeypatch)
    c = _entra(monkeypatch)
    due1 = retos.momento("88514", "2026-10-31", 1, SAB)
    m = int((due1 - SAB).total_seconds() // 60)
    _en(monkeypatch, c, m + 1)                                                                    # le aparece y no responde
    for extra in (5, 10, 14):
        _en(monkeypatch, c, m + extra)
    assert correos == []                                                                          # aún está dentro de sus 15 minutos
    _en(monkeypatch, c, m + 17)
    assert len(correos) == 1 and "no respondió" in correos[0]["subject"]
    _en(monkeypatch, c, m + 19); _supervisor().get("/api/checadas/conekta"); retos.barrer(SAB + dt.timedelta(minutes=m + 30))
    assert len(correos) == 1                                                                      # no se repite
    d = next(a for a in _supervisor().get("/api/checadas/conekta").json()["agentes"] if a["num"] == PID("88514"))["dias"]["2026-10-31"]
    assert d["gret"]["sr"] >= 1


def test_no_puede_terminar_la_jornada_con_un_reto_pendiente(monkeypatch):
    from app.guardias import retos
    _correos(monkeypatch)
    c = _entra(monkeypatch)
    due1 = retos.momento("88514", "2026-10-31", 1, SAB)
    m = int((due1 - SAB).total_seconds() // 60) + 2
    assert _en(monkeypatch, c, m)["reto"]
    r = c.post("/api/guardia/salida", json=EVID)
    assert r.status_code == 409 and "verificación pendiente" in r.json()["detail"]
    assert c.post("/api/guardia/reto", json=EVID).status_code == 200
    assert c.post("/api/guardia/salida", json=EVID).status_code == 200


def test_los_retos_aplican_a_la_guardia_y_a_home_entre_semana_pero_no_a_la_demo_salvo_que_se_encienda(monkeypatch):
    from app.guardias import retos
    assert retos.aplica("88514", "2026-10-31") is True                                           # sábado
    assert retos.aplica("88514", "2026-10-28") is True                                           # miércoles: jornada Home office (solo existe el registro si Auxiliares lo creó)
    monkeypatch.setenv("GUARDIA_DEMO_NUMS", "91304")
    assert retos.aplica("91304", "2026-10-28") is False                                          # cuenta de demostración entre semana
    monkeypatch.setenv("GUARDIA_RETOS_DEMO", "1")
    assert retos.aplica("91304", "2026-10-28") is True and retos.aplica("88514", "2026-10-28") is True
    monkeypatch.setenv("GUARDIA_RETOS", "off")
    assert retos.aplica("88514", "2026-10-31") is False and retos.aplica("88514", "2026-10-28") is False


# ---------------------------------------------------------------- solo el equipo operativo (el filtro de Ramsés y Rodrigo también es del servidor)
def _bitacora_con_no_operativos():
    import os
    path = os.environ["PERIOD_DATA_PATH"]
    pd = json.loads(open(path, encoding="utf-8").read())
    pd["periods"] = {"2026-10": {"x": 1}}
    pd["agentes_numeros"] += [{"num": "77001", "nombre": "Rangel Sanchez Ramses", "activo": True},
                              {"num": "77002", "nombre": "Contreras Bazan Rodrigo Israel", "activo": True}]
    pd["agentes_horarios"] = [{"num": "88514", "nombre": "Ana María Pérez López", "entrada": "09:00", "salida": "18:00"},
                              {"num": "77001", "nombre": "Rangel Sanchez Ramses", "entrada": "09:00", "salida": "18:00"},
                              {"num": "77002", "nombre": "Rodrigo Israel Contreras Bazán", "entrada": "09:00", "salida": "18:00"}]
    open(path, "w", encoding="utf-8").write(json.dumps(pd))


def test_el_servidor_no_ve_como_operativos_al_lider_ni_al_supervisor():
    _bitacora_con_no_operativos()
    nums = mapping.conekta_nums()
    assert "88514" in nums and "77001" not in nums and "77002" not in nums


def test_checadas_no_manda_al_navegador_a_ramses_ni_a_rodrigo():
    _bitacora_con_no_operativos()
    dia = {"e": 540, "s": 1080, "j": 540, "r": 0, "sa": 0, "x": 0, "i": []}
    cstore.save_cache("conekta", {"days": {"88514": {"2026-10-06": dia}, "77001": {"2026-10-06": dia}, "77002": {"2026-10-06": dia}},
                                  "names": {}, "semanales": [], "hoy": None})
    j = _supervisor().get("/api/checadas/conekta").json()
    assert [a["num"] for a in j["agentes"]] == [PID("88514")]
    assert "Ramses" not in json.dumps(j) and "Rodrigo" not in json.dumps(j)


def test_el_horario_de_no_operativos_no_sale_del_servidor():
    from app.access.profiles import Perfil
    _bitacora_con_no_operativos()
    for perfil in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        h = dash_mod.get_period_payload_for_profile(perfil)["agentes_horarios"]
        assert [x["nombre"] for x in h] == ["Ana María Pérez López"] and all("num" not in x for x in h)


def test_celular_y_computadora_a_la_vez(monkeypatch):
    """Iniciar sesión en la computadora NO cierra la del celular: el estado de la jornada vive en el servidor por No. de Empleado.
    Se puede registrar la entrada en un aparato y la salida en el otro (p. ej. la computadora no tiene cámara)."""
    activa(); a_sabado(monkeypatch)
    cel = agente_http()
    assert cel.post("/api/guardia/entrada", json=EVID).json()["estado"] == "en_turno"
    pc = agente_http()                                                           # segunda sesión, otro navegador
    assert pc.get("/api/guardia/estado").json()["estado"] == "en_turno"          # ve la jornada que abrió el celular
    assert cel.get("/api/guardia/estado").status_code == 200                     # el celular sigue con su sesión
    for h in range(1, 10):                                                       # la computadora (abierta todo el día) mantiene la jornada viva
        a_sabado(monkeypatch, SAB + dt.timedelta(hours=h))
        assert pc.post("/api/guardia/latido").json()["estado"] == "en_turno"
    r = cel.post("/api/guardia/salida", json=EVID).json()                        # la salida se marca desde el celular
    assert r["estado"] == "cerrado"
    assert pc.get("/api/guardia/estado").json()["estado"] == "cerrado"
