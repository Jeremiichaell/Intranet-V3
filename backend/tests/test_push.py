"""Avisos push (3-nov-2026): suscripciones, envío (simulado), presencia con la pestaña cerrada, verificaciones y recordatorios de guardia en casa."""
import datetime as dt
import json

import pytest

from app.asistencia import store as astore
from app.checadas import store as cstore
from app.guardias import push, retos, vigilancia
from app.guardias import store as gstore
from test_asistencia import clean_store, client  # noqa: F401  (clean_store: fixture autouse)
from test_guardia import (EVID, SAB, _correos, _en, _entra, a_sabado, activa, agente_http, entorno, http)  # noqa: F401  (entorno: fixture autouse)

NUM = "88514"
FECHA = "2026-10-31"
SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc123", "keys": {"p256dh": "BPk" + "x" * 80, "auth": "authkey123456"}}
ENVIOS = []


@pytest.fixture(autouse=True)
def push_listo(monkeypatch):
    """Claves y contacto de mentira, librería falsa y envío simulado: nada sale a internet."""
    monkeypatch.setenv("GUARDIA_PUSH_PUBLICA", "PUB")
    monkeypatch.setenv("GUARDIA_PUSH_PRIVADA", "PRIV")
    monkeypatch.setenv("GUARDIA_PUSH_CONTACTO", "mailto:ti@example.com")
    monkeypatch.setattr(push, "_libreria", lambda: object())
    ENVIOS.clear()

    def falso(sub, carga, ttl, urgente):
        ENVIOS.append(dict(json.loads(carga), endpoint=sub["endpoint"], ttl=ttl, urgente=urgente))
        return True, None
    monkeypatch.setattr(push, "_enviar_uno", falso)
    monkeypatch.setattr(push, "ASINCRONO", False)
    push.reset()
    yield
    push.reset()


def _sub(num=NUM, ep=None):
    s = json.loads(json.dumps(SUB))
    if ep:
        s["endpoint"] = ep
    return push.suscribir(num, s, "Mozilla/5.0 (iPhone)")


# ---------------------------------------------------------------- configuración y suscripciones
def test_sin_configuracion_todo_queda_apagado(monkeypatch):
    for v in ("GUARDIA_PUSH_PUBLICA", "GUARDIA_PUSH_PRIVADA", "GUARDIA_PUSH_CONTACTO"):
        monkeypatch.delenv(v)
    assert not push.configurado() and not push.activo() and push.cuantas(NUM) == 0 and not push.alcanzable(NUM)
    assert push.enviar(NUM, "t", "b") == 0
    monkeypatch.setenv("GUARDIA_PUSH_PUBLICA", "PUB"); monkeypatch.setenv("GUARDIA_PUSH_PRIVADA", "PRIV"); monkeypatch.setenv("GUARDIA_PUSH_CONTACTO", "mailto:a@b.c")
    assert push.configurado()
    monkeypatch.setenv("GUARDIA_PUSH", "off")
    assert not push.configurado()
    monkeypatch.delenv("GUARDIA_PUSH")
    monkeypatch.setattr(push, "_libreria", lambda: None)                          # sin pywebpush instalado
    assert not push.configurado()


def test_suscribir_valida_reasigna_y_limita():
    activa()
    for malo in ({}, {"endpoint": "http://x/y", "keys": {"p256dh": "a", "auth": "b"}}, {"endpoint": "https://x/y", "keys": {"p256dh": "a"}}):
        with pytest.raises(ValueError):
            push.suscribir(NUM, malo)
    assert _sub() == 1 and push.cuantas(NUM) == 1 and push.alcanzable(NUM)
    assert _sub() == 1                                                              # el mismo dispositivo no se duplica
    assert _sub("44591") == 1 and push.cuantas(NUM) == 0 and push.cuantas("44591") == 1     # el celular prestado pasa a la otra cuenta
    for i in range(7):
        _sub(NUM, f"https://fcm.googleapis.com/fcm/send/d{i}")
    assert push.cuantas(NUM) == push.MAX_SUB_POR_AGENTE


def test_baja_y_baja_de_agente():
    _sub(); _sub(NUM, "https://fcm.googleapis.com/fcm/send/otro")
    assert push.baja(NUM, SUB["endpoint"]) == 1 and push.cuantas(NUM) == 1
    assert push.baja_de_agente(NUM) == 1 and not push.alcanzable(NUM)


def test_si_no_se_puede_crear_la_tabla_los_avisos_se_apagan_y_el_registro_sigue(monkeypatch):
    def mal(*a, **k):
        raise RuntimeError("sin permiso para crear tablas")
    monkeypatch.setattr(push.Suscripcion.__table__, "create", mal)
    push.reset()
    assert not push.activo() and push.cuantas(NUM) == 0 and not push.alcanzable(NUM)
    with pytest.raises(RuntimeError):
        _sub()
    c = _entra(monkeypatch)                                                          # el registro de guardias sigue funcionando
    assert c.get("/api/guardia/estado").json()["estado"] == "en_turno"


# ---------------------------------------------------------------- envío
def test_enviar_llega_a_todos_los_dispositivos_y_el_texto_es_generico():
    activa(); _sub(); _sub(NUM, "https://fcm.googleapis.com/fcm/send/tel")
    assert push.enviar(NUM, "Verificación de presencia", "Confirma antes de las 11:00.", tag="reto", requiere=True) == 2
    assert {e["endpoint"] for e in ENVIOS} == {SUB["endpoint"], "https://fcm.googleapis.com/fcm/send/tel"}
    assert all(e["tag"] == "reto" and e["req"] and e["u"] == "/guardia" for e in ENVIOS)
    for e in ENVIOS:
        assert "Ana" not in json.dumps(e) and NUM not in json.dumps(e)                # nunca nombre ni número en el aviso
    assert push.enviar("99999", "t", "b") == 0                                         # sin dispositivos


def test_rechazo_definitivo_borra_la_suscripcion_y_los_fallos_repetidos_tambien(monkeypatch):
    _sub()
    monkeypatch.setattr(push, "_enviar_uno", lambda *a: (False, 410))
    assert push.enviar(NUM, "t", "b") == 0 and push.cuantas(NUM) == 0                  # el navegador revocó el permiso
    push.reset(); _sub()
    monkeypatch.setattr(push, "_enviar_uno", lambda *a: (False, 500))
    for _ in range(push.MAX_FALLOS - 1):
        push.enviar(NUM, "t", "b")
        assert push.cuantas(NUM) == 1
    push.enviar(NUM, "t", "b")
    assert push.cuantas(NUM) == 0


def test_una_vez_no_repite(monkeypatch):
    assert push.una_vez("a|b") and not push.una_vez("a|b") and push.una_vez("a|c")


def test_las_claves_vapid_que_se_generan_sirven():
    k = push.generar_claves()
    assert len(k["GUARDIA_PUSH_PUBLICA"]) == 87 and len(k["GUARDIA_PUSH_PRIVADA"]) == 43


# ---------------------------------------------------------------- rutas
def test_rutas_del_agente(monkeypatch):
    activa(); a_sabado(monkeypatch)
    c = agente_http()
    r = c.get("/api/guardia/push/clave").json()
    assert r == {"activo": True, "clave": "PUB", "clave_ok": False, "dispositivos": 0}          # «PUB» de prueba no es una clave VAPID real (parche 18.27 lo avisa)
    assert c.post("/api/guardia/push/suscribir", json={"endpoint": "http://x", "keys": {}}).status_code in (400, 422)
    assert c.post("/api/guardia/push/suscribir", json=SUB).json() == {"ok": True, "dispositivos": 1}
    assert c.get("/api/guardia/push/clave").json()["dispositivos"] == 1
    assert c.post("/api/guardia/push/prueba").json()["enviados"] == 1 and ENVIOS[-1]["tag"] == "prueba"
    assert c.post("/api/guardia/push/prueba").status_code == 429                      # no se puede disparar en ráfaga
    assert c.post("/api/guardia/push/baja", json={"endpoint": SUB["endpoint"]}).json()["dispositivos"] == 0
    assert http().get("/api/guardia/push/clave").status_code == 401                    # sin sesión de agente no se entra


def test_servidor_sin_avisos_responde_que_no_estan_disponibles(monkeypatch):
    monkeypatch.delenv("GUARDIA_PUSH_PRIVADA")
    activa(); a_sabado(monkeypatch)
    c = agente_http()
    assert c.get("/api/guardia/push/clave").json() == {"activo": False, "clave": "", "clave_ok": True, "dispositivos": 0}
    assert c.post("/api/guardia/push/suscribir", json=SUB).status_code == 503


def test_service_worker_manifiesto_e_iconos_se_sirven_sin_sesion():
    c = http()
    sw = c.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"] and sw.headers["service-worker-allowed"] == "/" and "showNotification" in sw.text
    m = c.get("/guardia.webmanifest").json()
    assert m["start_url"] == "/guardia" and m["display"] == "standalone" and len(m["icons"]) == 2
    for ruta in ("/guardia-icono-192.png", "/guardia-icono-512.png", "/guardia-icono-180.png", "/guardia-badge-96.png"):
        r = c.get(ruta)
        assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"
    assert c.get("/guardia-icono-999.png").status_code == 404


def test_dar_de_baja_la_cuenta_borra_sus_dispositivos(monkeypatch):
    activa(); _sub()
    from app.routers import guardia as gr
    monkeypatch.setattr(gr, "_direccion", lambda request: "dir@x.com")
    r = http().post("/api/guardia/admin/baja", json={"num": NUM})
    assert r.status_code == 200 and push.cuantas(NUM) == 0


# ---------------------------------------------------------------- presencia con la pestaña cerrada
def _due1(num=NUM):
    return retos.momento(num, FECHA, 1, SAB)


def _a(monkeypatch, t):
    a_sabado(monkeypatch, t)
    return t


def test_sin_avisos_todo_sigue_como_antes(monkeypatch):
    """Quien no activó avisos: si cierra la pestaña deja de estar en turno y la verificación no se le pide."""
    c = _entra(monkeypatch)
    t = _due1() + dt.timedelta(minutes=2)
    _a(monkeypatch, t)                                                              # sin latidos desde la entrada
    e = c.get("/api/guardia/estado").json()
    assert e["estado"] == "vencida" and e["reto"] is None
    with gstore.sesion() as s:
        assert [x["estado"] for x in retos.estados(s, s.query(gstore.Registro).one(), t)][0] != "pend"


def test_con_avisos_la_jornada_sigue_abierta_aunque_cierre_la_pestana(monkeypatch):
    c = _entra(monkeypatch)
    push.suscribir(NUM, SUB)
    t = _a(monkeypatch, _due1() + dt.timedelta(minutes=2))                           # horas sin latidos: pestaña cerrada
    e = c.get("/api/guardia/estado").json()
    assert e["estado"] == "en_turno" and e["reto"] and e["reto"]["k"] == 1            # al abrirla por el aviso, la verificación está esperando
    assert c.post("/api/guardia/reto", json=EVID).status_code == 200
    assert c.get("/api/guardia/estado").json()["reto"] is None
    _a(monkeypatch, SAB + dt.timedelta(hours=7))
    assert c.post("/api/guardia/latido").json()["estado"] == "en_turno"               # un hueco largo no la mata (con avisos)
    assert c.post("/api/guardia/salida", json=EVID).status_code in (200, 409)         # puede cerrarse; 409 solo si hay otra verificación pendiente


def test_vigilancia_manda_el_aviso_de_la_verificacion_una_vez_y_un_recordatorio(monkeypatch):
    c = _entra(monkeypatch)
    push.suscribir(NUM, SUB)
    due = _due1()
    _a(monkeypatch, due - dt.timedelta(minutes=1))
    vigilancia._push_retos(gstore.ahora())
    assert ENVIOS == []                                                              # todavía no toca
    _a(monkeypatch, due + dt.timedelta(minutes=1))
    vigilancia._push_retos(gstore.ahora()); vigilancia._push_retos(gstore.ahora())    # dos barridos seguidos: un solo aviso
    assert len(ENVIOS) == 1 and ENVIOS[0]["tag"] == "reto" and ENVIOS[0]["req"] is True and "Confirma" in ENVIOS[0]["b"]
    assert ENVIOS[0]["ttl"] == 15 * 60
    _a(monkeypatch, due + dt.timedelta(minutes=11))                                   # quedan 4 minutos: un recordatorio
    vigilancia._push_retos(gstore.ahora()); vigilancia._push_retos(gstore.ahora())
    assert len(ENVIOS) == 2 and "pocos minutos" in ENVIOS[1]["b"]
    assert c.post("/api/guardia/reto", json=EVID).status_code == 200                  # responde: ya no se le insiste
    vigilancia._push_retos(gstore.ahora())
    assert len(ENVIOS) == 2


def test_sin_dispositivos_la_vigilancia_no_manda_nada(monkeypatch):
    _entra(monkeypatch)
    _a(monkeypatch, _due1() + dt.timedelta(minutes=1))
    vigilancia._push_retos(gstore.ahora())
    assert ENVIOS == []


def test_si_no_responde_se_marca_sin_respuesta_y_el_correo_dice_que_se_le_aviso(monkeypatch):
    correos = _correos(monkeypatch)
    _entra(monkeypatch)
    push.suscribir(NUM, SUB)
    due = _due1()
    _a(monkeypatch, due + dt.timedelta(minutes=1))
    vigilancia._push_retos(gstore.ahora())                                           # se le avisó al dispositivo
    _a(monkeypatch, due + dt.timedelta(minutes=17))
    vigilancia._push_retos(gstore.ahora()); vigilancia._push_retos(gstore.ahora())
    assert len(correos) == 1 and "no respondió" in correos[0]["subject"]
    assert "notificación" in correos[0]["text"] and "avisos activos" in correos[0]["text"]
    assert "confírmalo con la persona" in correos[0]["text"]


def test_sin_aviso_entregado_no_se_acusa_a_nadie(monkeypatch):
    """Con avisos activos pero sin que el servicio push haya aceptado el envío, no hay evidencia de que se le avisó: no se marca sin respuesta."""
    correos = _correos(monkeypatch)
    _entra(monkeypatch)
    push.suscribir(NUM, SUB)
    monkeypatch.setattr(push, "_enviar_uno", lambda *a: (False, 500))
    due = _due1()
    _a(monkeypatch, due + dt.timedelta(minutes=1))
    vigilancia._push_retos(gstore.ahora())
    _a(monkeypatch, due + dt.timedelta(minutes=17))
    vigilancia._push_retos(gstore.ahora())
    assert correos == []


# ---------------------------------------------------------------- recordatorios de la guardia en casa
def _marca_g(inicio="09:00", fin="15:00", cod="G"):
    astore.apply_incidencia("conekta", "sup@x.com", ["Ana Pérez"], FECHA, FECHA, cod, None, None, inicio, fin)
    ds = astore.load("conekta")
    for a in ds["agents"]:
        if a["name"] == "Ana Pérez":
            a["num"] = NUM
    astore._atomic_write(astore._path("conekta", "json"), json.dumps(ds))


def _revisa(monkeypatch, hh, mm):
    t = dt.datetime(2026, 10, 31, hh + 6, mm)                                          # UTC = CDMX + 6
    a_sabado(monkeypatch, t)
    vigilancia.revisar(t)


def test_recordatorio_de_entrada_a_la_hora_y_antes_del_retardo_solo_una_vez(monkeypatch):
    activa(); push.suscribir(NUM, SUB); _marca_g()
    _revisa(monkeypatch, 8, 59)
    assert ENVIOS == []
    _revisa(monkeypatch, 9, 0); _revisa(monkeypatch, 9, 1)
    assert [e["tag"] for e in ENVIOS] == ["entrada"] and "09:00" in ENVIOS[0]["b"]
    _revisa(monkeypatch, 9, 8); _revisa(monkeypatch, 9, 9)
    assert len(ENVIOS) == 2 and "retardo" in ENVIOS[1]["b"]
    _revisa(monkeypatch, 10, 5)                                                          # ya pasó la hora de falta: no se insiste
    assert len(ENVIOS) == 2


def test_no_hay_recordatorio_de_entrada_si_ya_registro_ni_para_guardia_presencial(monkeypatch):
    activa(); push.suscribir(NUM, SUB); _marca_g()
    a_sabado(monkeypatch, dt.datetime(2026, 10, 31, 15, 0))
    c = agente_http()
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200
    _revisa(monkeypatch, 9, 1)
    assert [e for e in ENVIOS if e["tag"] == "entrada"] == []
    _marca_g(cod="GP")
    ENVIOS.clear()
    _revisa(monkeypatch, 9, 2)
    assert ENVIOS == []                                                                   # la presencial usa el checador, no el login


def test_recordatorio_de_salida_pasada_la_hora_y_la_insistencia(monkeypatch):
    activa(); push.suscribir(NUM, SUB); _marca_g()
    a_sabado(monkeypatch, dt.datetime(2026, 10, 31, 15, 0))
    c = agente_http()
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200
    _revisa(monkeypatch, 14, 59)
    assert [e for e in ENVIOS if e["tag"] == "salida"] == []
    _revisa(monkeypatch, 15, 1); _revisa(monkeypatch, 15, 2)
    assert [e["tag"] for e in ENVIOS if e["tag"] == "salida"] == ["salida"]
    _revisa(monkeypatch, 15, 21)
    assert len([e for e in ENVIOS if e["tag"] == "salida"]) == 2 and "Sigues con la jornada abierta" in ENVIOS[-1]["b"]

def test_solo_se_aceptan_direcciones_de_servicios_push():
    """Ángel (4-nov): el servidor hace POST al endpoint; una dirección interna (SSRF) no debe poder registrarse."""
    activa()
    keys = {"p256dh": "BPk" + "x" * 80, "auth": "authkey123456"}
    buenos = ["https://fcm.googleapis.com/fcm/send/abc", "https://updates.push.services.mozilla.com/wpush/v2/abc",
              "https://web.push.apple.com/QAb", "https://wns2-par02p.notify.windows.com/w/?token=x", "https://FCM.GoogleAPIs.com/wp/abc"]
    malos = ["https://localhost/x", "https://127.0.0.1/x", "https://10.0.0.5/x", "https://169.254.169.254/latest/meta-data/",
             "https://fcm.googleapis.com.evil.com/x", "https://evil.com/fcm.googleapis.com", "https://evil.com/?h=fcm.googleapis.com",
             "https://user:pw@fcm.googleapis.com/x", "https://fcm.googleapis.com@evil.com/x", "https://fcm.googleapis.com:8443/x",
             "https://push.services.mozilla.com/x", "https://notify.windows.com/x", "https://evilpush.apple.com/x", "https://[::1]/x"]
    for ep in malos:
        with pytest.raises(ValueError):
            push.suscribir(NUM, {"endpoint": ep, "keys": keys})
    for i, ep in enumerate(buenos):
        assert push.suscribir(NUM, {"endpoint": ep, "keys": keys}) == min(i + 1, push.MAX_SUB_POR_AGENTE)
