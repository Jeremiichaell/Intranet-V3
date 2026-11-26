"""
Pruebas del módulo de checadas (cliente, sincronización, endpoints) contra una API de asistencia SIMULADA
(tests/fake_asistencia_api.py, armada con la referencia de TI del 20-oct-2026).
*** No se probó contra la API real: el token solo funciona desde las IPs de la oficina. ***
Correr desde backend/:   python -m pytest tests -q
"""
import datetime as dt
import json
import os
import shutil
import socket

import pytest
from starlette.testclient import TestClient

from app.checadas import client as api
from app.checadas import mapping, store, sync
from app.main import app
from app.routers import dashboard as dash_mod
import fake_asistencia_api as fake
from test_asistencia import session_cookie

TZ = sync.TZ
PID = lambda n: mapping.public_id("conekta", n)           # el navegador ve identificadores opacos, no el No. de Empleado
NOW = dt.datetime(2026, 10, 20, 12, 0, tzinfo=TZ)        # martes, dentro del horario del servicio
TODAY = NOW.date()


@pytest.fixture(scope="module")
def server():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv, _ = fake.serve(port)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True


@pytest.fixture(autouse=True)
def limpio(tmp_path, monkeypatch, server):
    monkeypatch.setenv("ASISTENCIA_API_FINDE_SIEMPRE", "0")          # estas pruebas son del modo anterior (solo fines de semana con GP); el modo nuevo se prueba en test_auxiliares_home.py
    d = store.data_dir()
    for n in os.listdir(d):
        p = os.path.join(d, n)
        shutil.rmtree(p) if os.path.isdir(p) else os.unlink(p)
    fake.S.reset(); fake.S.today = TODAY
    pd = tmp_path / "period_data.json"
    pd.write_text(json.dumps({"periods": {}, "agentes_numeros": [
        {"num": "88514", "nombre": "Ana Pérez", "activo": True}, {"num": "44591", "nombre": "Luis Gómez", "activo": True}]}))
    monkeypatch.setenv("PERIOD_DATA_PATH", str(pd)); monkeypatch.setattr(dash_mod, "PERIOD_DATA_PATH", str(pd))
    monkeypatch.setenv("ASISTENCIA_API_TOKEN", fake.TOKEN)
    monkeypatch.setenv("ASISTENCIA_API_URL", server)
    monkeypatch.delenv("ASISTENCIA_API_EMPRESA", raising=False)
    yield pd


def cli(server, tok=fake.TOKEN, delays=(0, 0, 0)):
    return api.Client(base=server, tok=tok, delays=delays, min_interval=0, sleep=lambda s: None)


# ---------------------------------------------------------------- cliente
def test_chunks_respeta_93_dias():
    parts = list(api.chunks(dt.date(2026, 1, 1), dt.date(2026, 10, 20)))
    assert all((b - a).days + 1 <= 93 for a, b in parts)
    assert parts[0][0] == dt.date(2026, 1, 1) and parts[-1][1] == dt.date(2026, 10, 20)
    assert all(parts[i][1] + dt.timedelta(days=1) == parts[i + 1][0] for i in range(len(parts) - 1))


def test_solo_https_salvo_localhost():
    with pytest.raises(ValueError):
        api.Client(base="http://asistencia.grupocsi.com/api/v1", tok="x")
    api.Client(base="https://asistencia.grupocsi.com/api/v1", tok="x")
    api.Client(base="http://127.0.0.1:9", tok="x")


def test_sin_token_no_hay_cliente(monkeypatch):
    monkeypatch.delenv("ASISTENCIA_API_TOKEN")
    with pytest.raises(api.ApiError):
        api.Client(base="https://x.example/api")


def test_reintenta_429_y_500_y_luego_funciona(server):
    fake.S.fail_next = [429, 500]
    c = cli(server)
    assert c.asistencia(TODAY - dt.timedelta(days=3), TODAY)["dias"]
    assert c.calls == 3


def test_se_rinde_tras_los_reintentos(server):
    fake.S.fail_next = [429] * 10
    with pytest.raises(api.ApiUnavailable):
        cli(server).asistencia(TODAY - dt.timedelta(days=3), TODAY)


def test_401_no_se_reintenta(server):
    with pytest.raises(api.ApiAuthError):
        cli(server, tok="otro").asistencia(TODAY - dt.timedelta(days=3), TODAY)
    assert fake.S.auth_fail == 1


def test_422_trae_el_detalle(server):
    with pytest.raises(api.ApiParamError) as e:
        cli(server).get("asistencia", desde="2026-01-01", hasta="2026-10-20")
    assert "93" in str(e.value)


def test_paginacion_de_checadas(server):
    fake.S.punches = [(i, "88514" if i % 2 else "44591", f"{TODAY}T09:{i:02d}:00") for i in range(1, 8)]
    pages = list(cli(server).checadas(TODAY))
    assert sum(len(p) for p in pages) == 7
    # limite chico -> varias páginas
    c = cli(server)
    got = []
    cursor = 0
    while True:
        d = c.get("checadas", desde=str(TODAY), hasta=str(TODAY), despues_de=cursor, limite=3)
        got += d["checadas"]
        if d["siguiente"] is None:
            break
        cursor = d["siguiente"]
    assert len(got) == 7


# ---------------------------------------------------------------- mapping
def test_to_min_formatos():
    assert mapping.to_min("09:12:00") == 552 and mapping.to_min("2026-09-29T08:57:27") == 537
    assert mapping.to_min("9:05") == 545 and mapping.to_min(None) is None and mapping.to_min("raro") is None
    assert mapping.to_min("25:00") is None


def test_norm_dia_tolera_campos_faltantes_y_typo():
    r = mapping.norm_dia({"num": 88514.0, "fecha": "2026-10-01", "minututos_jornada": 540, "incidencias": ["Falta"]})
    assert r[0] == "88514" and r[3]["j"] == 540 and r[3]["e"] is None and r[3]["i"] == ["Falta"] and r[3]["x"] == 0
    assert mapping.norm_dia({"num": "", "fecha": "2026-10-01"}) is None
    assert mapping.norm_dia({"num": "1", "fecha": "raro"}) is None


# ---------------------------------------------------------------- sincronización
def test_ciclo_completo_filtra_por_campana(server):
    st = sync.run_cycle("conekta", NOW, cli(server))
    assert st["estado"] == "ok" and st["ok_at"]
    c = store.load_cache("conekta")
    assert set(c["days"]) == {"88514", "44591"}
    assert c["days"]["88514"][(TODAY - dt.timedelta(days=7)).isoformat()]["x"] == 90          # martes con extra oficial
    # PRIVACIDAD: nada de otras campañas/empresas llegó al disco
    raw = open(os.path.join(store.data_dir(), "conekta.json"), encoding="utf-8").read()
    assert "Janet" not in raw and "90369" not in raw and "70001" not in raw and "Ajena" not in raw
    assert all(w["num"] in ("88514", "44591") for w in c["semanales"])
    # la primera vez pide el histórico completo (60 días) y sin solo_incidencias
    first = [p for n, p in fake.S.calls if n == "asistencia"][0]
    assert first["solo_incidencias"] is False and (TODAY - dt.date.fromisoformat(first["desde"])).days == 60


def test_segundo_ciclo_no_repite_asistencia_antes_de_tiempo(server):
    sync.run_cycle("conekta", NOW, cli(server))
    n1 = sum(1 for n, _ in fake.S.calls if n == "asistencia")
    sync.run_cycle("conekta", NOW + dt.timedelta(minutes=2), cli(server))
    assert sum(1 for n, _ in fake.S.calls if n == "asistencia") == n1            # aún no toca (cada 10 min)
    sync.run_cycle("conekta", NOW + dt.timedelta(minutes=11), cli(server))
    assert sum(1 for n, _ in fake.S.calls if n == "asistencia") == n1 + 1
    last = [p for n, p in fake.S.calls if n == "asistencia"][-1]
    assert (TODAY - dt.date.fromisoformat(last["desde"])).days == 14               # solo la ventana corta


def test_checadas_de_hoy_incrementales(server):
    fake.S.punches = [(1, "88514", f"{TODAY}T08:57:00"), (2, "90369", f"{TODAY}T08:30:00"), (3, "44591", f"{TODAY}T09:03:00")]
    sync.run_cycle("conekta", NOW, cli(server))
    hoy = store.load_cache("conekta")["hoy"]
    assert hoy["fecha"] == str(TODAY) and hoy["p"] == {"88514": [537], "44591": [543]} and hoy["last_id"] == 3   # la de otra campaña no se guarda
    fake.S.punches.append((4, "88514", f"{TODAY}T11:00:00"))
    fake.S.calls.clear()
    sync.run_cycle("conekta", NOW + dt.timedelta(minutes=2), cli(server))
    ch = [p for n, p in fake.S.calls if n == "checadas"]
    assert ch[0]["despues_de"] == 3                                               # solo lo nuevo
    assert store.load_cache("conekta")["hoy"]["p"]["88514"] == [537, 660]


def test_cambio_de_dia_reinicia_el_cursor(server):
    fake.S.punches = [(1, "88514", f"{TODAY}T08:57:00")]
    sync.run_cycle("conekta", NOW, cli(server))
    fake.S.today = TODAY + dt.timedelta(days=1)
    sync.run_cycle("conekta", NOW + dt.timedelta(days=1), cli(server))
    hoy = store.load_cache("conekta")["hoy"]
    assert hoy["fecha"] == str(TODAY + dt.timedelta(days=1)) and hoy["p"] == {} and hoy["last_id"] == 0


def test_fuera_de_horario_no_llama(server):
    sab = dt.datetime(2026, 10, 24, 12, 0, tzinfo=TZ)
    st = sync.run_cycle("conekta", sab, cli(server))
    assert st["estado"] == "fuera_de_horario" and not fake.S.calls
    noche = dt.datetime(2026, 10, 20, 22, 30, tzinfo=TZ)
    assert sync.run_cycle("conekta", noche, cli(server))["estado"] == "fuera_de_horario" and not fake.S.calls


def test_fuera_de_horario_conserva_lo_ultimo(server):
    sync.run_cycle("conekta", NOW, cli(server))
    sync.run_cycle("conekta", dt.datetime(2026, 10, 24, 12, 0, tzinfo=TZ), cli(server))
    st = store.load_status("conekta")
    assert st["estado"] == "fuera_de_horario" and st["ok_at"] and store.load_cache("conekta")["days"]


def test_sin_agentes_no_llama_a_la_api(server, limpio):
    limpio.write_text(json.dumps({"periods": {}}))
    st = sync.run_cycle("conekta", NOW, cli(server))
    assert st["estado"] == "sin_agentes" and not fake.S.calls


def test_sin_token_no_llama(server, monkeypatch):
    monkeypatch.delenv("ASISTENCIA_API_TOKEN")
    st = sync.run_cycle("conekta", NOW)
    assert st["estado"] == "sin_token" and not fake.S.calls


def test_401_detiene_todo_y_escala_la_espera(server):
    mal = cli(server, tok="revocado")
    st = sync.run_cycle("conekta", NOW, mal)
    assert st["estado"] == "auth" and st["blocked_until"] and "revocado" not in json.dumps(st)
    assert fake.S.auth_fail == 1
    # dentro de la pausa NO se vuelve a llamar (evita el bloqueo de IP)
    sync.run_cycle("conekta", NOW + dt.timedelta(minutes=30), mal)
    assert fake.S.auth_fail == 1
    # pasada la pausa se intenta UNA vez; si vuelve a fallar, la pausa se duplica
    st2 = sync.run_cycle("conekta", NOW + dt.timedelta(hours=1, minutes=1), mal)
    assert fake.S.auth_fail == 2 and st2["auth_fallos"] == 2
    dur = dt.datetime.fromisoformat(st2["blocked_until"]) - (NOW + dt.timedelta(hours=1, minutes=1))
    assert dur >= dt.timedelta(hours=2) - dt.timedelta(seconds=2)


def test_recupera_tras_401(server):
    sync.run_cycle("conekta", NOW, cli(server, tok="mal"))
    st = sync.run_cycle("conekta", NOW + dt.timedelta(hours=2), cli(server))
    assert st["estado"] == "ok" and "blocked_until" not in st and st["auth_fallos"] == 0


def test_api_caida_conserva_datos_y_avisa(server):
    sync.run_cycle("conekta", NOW, cli(server))
    fake.S.fail_next = [500] * 10
    st = sync.run_cycle("conekta", NOW + dt.timedelta(minutes=11), cli(server))
    assert st["estado"] == "error" and store.load_cache("conekta")["days"]


def test_el_token_no_aparece_en_el_estado_ni_en_los_logs(server, caplog):
    caplog.set_level("DEBUG")
    sync.run_cycle("conekta", NOW, cli(server))
    sync.run_cycle("conekta", NOW + dt.timedelta(hours=3), cli(server, tok="secreto-xyz"))
    blob = json.dumps(store.load_status("conekta")) + caplog.text
    assert fake.TOKEN not in blob and "secreto-xyz" not in blob
    for n in os.listdir(store.data_dir()):
        p = os.path.join(store.data_dir(), n)
        if os.path.isfile(p):
            assert fake.TOKEN.encode() not in open(p, "rb").read()


def test_empresa_opcional_se_envia(server, monkeypatch):
    monkeypatch.setenv("ASISTENCIA_API_EMPRESA", "INOVITZ")
    sync.run_cycle("conekta", NOW, cli(server))
    assert [p for n, p in fake.S.calls if n == "asistencia"][0]["empresa"] == "INOVITZ"


def test_hilo_de_fondo_solo_con_token(monkeypatch):
    monkeypatch.delenv("ASISTENCIA_API_TOKEN")
    assert sync.start_background() is False
    monkeypatch.setenv("ASISTENCIA_API_TOKEN", "x"); monkeypatch.setenv("ASISTENCIA_API_SYNC", "0")
    assert sync.start_background() is False


# ---------------------------------------------------------------- endpoints
def http(perfil="Supervisor"):
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie(perfil=perfil))
    return c


def test_get_requiere_sesion_y_campana_valida():
    assert TestClient(app, base_url="https://testserver").get("/api/checadas/conekta").status_code == 401
    assert http().get("/api/checadas/otra").status_code == 404


def test_get_vacio_antes_de_sincronizar():
    j = http().get("/api/checadas/conekta").json()
    assert j["disponible"] is False and j["agentes"] == []


def test_get_con_datos_y_sin_otras_personas(server):
    sync.run_cycle("conekta", NOW, cli(server))
    j = http().get("/api/checadas/conekta").json()
    assert j["disponible"] and [a["num"] for a in j["agentes"]] == [PID("88514"), PID("44591")]
    assert "Janet" not in json.dumps(j) and j["estado"]["estado"] == "ok"
    ana = j["agentes"][0]
    assert ana["nombre"] == "Ana Pérez" and ana["dias"][(TODAY - dt.timedelta(days=7)).isoformat()]["x"] == 90


def test_si_sale_de_la_bitacora_ya_no_se_muestra(server, limpio):
    sync.run_cycle("conekta", NOW, cli(server))
    limpio.write_text(json.dumps({"periods": {}, "agentes_numeros": [{"num": "88514", "nombre": "Ana Pérez"}]}))
    assert [a["num"] for a in http().get("/api/checadas/conekta").json()["agentes"]] == [PID("88514")]


def test_autorizar_flujo_completo(server):
    sync.run_cycle("conekta", NOW, cli(server))
    f = (TODAY - dt.timedelta(days=7)).isoformat()
    c = http()
    v0 = c.get("/api/checadas/conekta/estado").json()["version"]
    j = c.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": f, "estado": "ok"}]}).json()
    assert j["agentes"][0]["dias"][f]["aut"] == "ok" and j["version"] > v0
    # el que autorizó no viaja al navegador
    assert "sup@example.com" not in json.dumps(j)
    j = c.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": f, "estado": "no"}]}).json()
    assert j["agentes"][0]["dias"][f]["aut"] == "no"
    j = c.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": f, "estado": ""}]}).json()
    assert "aut" not in j["agentes"][0]["dias"][f]
    log = open(os.path.join(store.data_dir(), "conekta.log.jsonl"), encoding="utf-8").read().strip().splitlines()
    assert len(log) == 3 and json.loads(log[0])["who"] == "sup@example.com" and json.loads(log[2])["estado"] == "revertida"


def test_no_se_autoriza_un_dia_sin_extra_ni_ajeno(server):
    sync.run_cycle("conekta", NOW, cli(server))
    c = http()
    f_sin = (TODAY - dt.timedelta(days=6)).isoformat()                 # miércoles: sin extra
    r = c.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": f_sin, "estado": "ok"}]})
    assert r.status_code == 400 and "hora extra" in r.json()["detail"]
    r = c.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("90369"), "fecha": f_sin, "estado": "ok"}]})
    assert r.status_code == 400                                         # otra campaña
    assert c.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": "ayer", "estado": "ok"}]}).status_code == 422
    assert c.post("/api/checadas/conekta/autorizar", json={"items": []}).status_code == 422
    assert c.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": f_sin, "estado": "quizas"}]}).status_code == 422


def test_autorizar_requiere_sesion():
    r = TestClient(app, base_url="https://testserver").post("/api/checadas/conekta/autorizar", json={"items": [{"num": "1", "fecha": "2026-10-01", "estado": "ok"}]})
    assert r.status_code == 401


def test_si_rh_cambia_los_minutos_la_autorizacion_queda_pendiente(server):
    sync.run_cycle("conekta", NOW, cli(server))
    f = (TODAY - dt.timedelta(days=7)).isoformat()
    c = http()
    c.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": f, "estado": "ok"}]})
    fake.S.extra[("88514", f)] = 120                                      # RH ajusta los minutos
    sync.run_cycle("conekta", NOW + dt.timedelta(minutes=11), cli(server))
    d = c.get("/api/checadas/conekta").json()["agentes"][0]["dias"][f]
    assert d["x"] == 120 and "aut" not in d and d["aut_old"] is True


def test_period_data_no_expone_agentes_numeros_al_navegador(limpio):
    from app.access.profiles import Perfil
    pd = json.loads(limpio.read_text()); pd["periods"] = {"2026-10": {"x": 1}}
    limpio.write_text(json.dumps(pd))
    for perfil in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        out = dash_mod.get_period_payload_for_profile(perfil)
        assert "agentes_numeros" not in out and "periods" in out


def test_persona_con_solo_checadas_de_hoy_aparece(server):
    cache = {"days": {"88514": {"2026-10-13": {"e": 540, "s": 1080, "j": 540, "r": 0, "sa": 0, "x": 0, "i": []}}},
             "names": {}, "semanales": [], "hoy": {"fecha": str(TODAY), "last_id": 5, "p": {"44591": [540]}}}
    store.save_cache("conekta", cache)
    j = http().get("/api/checadas/conekta").json()
    assert {a["num"] for a in j["agentes"]} == {PID("88514"), PID("44591")} and j["hoy"]["p"] == {PID("44591"): [540]}


# ---------------------------------------------------------------- extras calculadas por el dashboard (RH las apagó el 1-oct) y privacidad
def _dia(e, s, x=0, i=None):
    return {"e": e, "s": s, "j": 540, "r": 0, "sa": 0, "x": x, "i": i or []}


def _cache(days):
    return {"days": days, "names": {}, "semanales": [], "hoy": None}


def test_extra_propia_regla_de_8h_laboradas(monkeypatch):
    assert mapping.extra_propia(_dia(540, 1080)) == 0                  # 09:00–18:00 = 8 h laboradas
    assert mapping.extra_propia(_dia(540, 1155)) == 75                 # 09:00–19:15 = 9 h 15 en sitio = 75 min de extra
    assert mapping.extra_propia({"e": 540, "s": None}) == 0            # sin salida
    assert mapping.extra_propia(_dia(1320, 300)) == 0                  # turno que cruza medianoche: no se calcula
    monkeypatch.setenv("ASISTENCIA_EXTRA_TOL_MIN", "15")
    assert mapping.extra_propia(_dia(540, 1090)) == 0 and mapping.extra_propia(_dia(540, 1100)) == 20


def test_con_rh_apagado_el_dashboard_calcula_la_extra_y_se_autoriza():
    store.save_cache("conekta", _cache({"88514": {"2026-10-06": _dia(540, 1155), "2026-09-22": _dia(540, 1080, x=0), "2026-09-23": _dia(540, 1140, x=60)}}))
    c = http()
    d = c.get("/api/checadas/conekta").json()["agentes"][0]["dias"]
    assert d["2026-10-06"]["x"] == 75 and d["2026-10-06"]["xs"] == "dash"
    assert d["2026-09-23"]["x"] == 60 and d["2026-09-23"]["xs"] == "rh"          # antes del corte manda RH
    j = c.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": "2026-10-06", "estado": "ok"}]}).json()
    assert j["agentes"][0]["dias"]["2026-10-06"]["aut"] == "ok"
    r = c.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": "2026-09-22", "estado": "ok"}]})
    assert r.status_code == 400                                                  # sin extra no se autoriza


def test_si_rh_vuelve_a_calcular_extras_manda_rh():
    store.save_cache("conekta", _cache({"88514": {"2026-10-06": _dia(540, 1155, x=0), "2026-10-07": _dia(540, 1110, x=30, i=["Hora extra"])}}))
    d = http().get("/api/checadas/conekta").json()["agentes"][0]["dias"]
    assert d["2026-10-06"]["x"] == 0 and d["2026-10-06"]["xs"] == "rh" and d["2026-10-07"]["x"] == 30


def test_la_autorizacion_propia_se_invalida_si_cambian_las_checadas():
    store.save_cache("conekta", _cache({"88514": {"2026-10-06": _dia(540, 1155)}}))
    c = http()
    c.post("/api/checadas/conekta/autorizar", json={"items": [{"num": PID("88514"), "fecha": "2026-10-06", "estado": "ok"}]})
    store.save_cache("conekta", _cache({"88514": {"2026-10-06": _dia(540, 1170)}}))       # salió 15 min más tarde
    d = http().get("/api/checadas/conekta").json()["agentes"][0]["dias"]["2026-10-06"]
    assert d["x"] == 90 and "aut" not in d and d["aut_old"] is True


def test_semanas_con_extras_propias_dobles_y_triples():
    # lunes 75 min (09:00–19:15), martes y miércoles 300 min cada uno (08:00–22:00) = 675 min: 540 dobles + 135 triples
    days = {"88514": {"2026-10-05": _dia(540, 1155), "2026-10-06": _dia(480, 1320), "2026-10-07": _dia(480, 1320)}}
    cache = _cache(days)
    cache["semanales"] = [{"num": "88514", "semana": "2026-S39", "inicio": "2026-09-21", "dias": 1, "x": 45, "dob": 45, "tri": 0}]
    store.save_cache("conekta", cache)
    j = http().get("/api/checadas/conekta").json()
    sem = {w["inicio"]: w for w in j["semanales"]}
    iso = dt.date(2026, 10, 5).isocalendar()
    assert sem["2026-09-21"]["x"] == 45 and "src" not in sem["2026-09-21"]                    # semana anterior al corte: tal cual RH
    w = sem["2026-10-05"]
    assert w["semana"] == f"{iso[0]}-S{iso[1]:02d}" and w["dias"] == 3 and w["src"] == "dash" and w["num"] == PID("88514")
    assert (w["x"], w["dob"], w["tri"]) == (675, 540, 135)


def test_el_no_de_empleado_no_viaja_al_navegador(server, limpio):
    sync.run_cycle("conekta", NOW, cli(server))
    j = http().get("/api/checadas/conekta").json()
    txt = json.dumps(j)
    assert "88514" not in txt and "44591" not in txt
    assert all(a["num"].startswith("e") and len(a["num"]) == 13 for a in j["agentes"])
    pd = json.loads(limpio.read_text()); pd["periods"] = {"2026-10": {"x": 1}}
    pd["agentes_horarios"] = [{"num": "88514", "nombre": "Ana Pérez", "entrada": "09:00", "salida": "18:00"}]
    limpio.write_text(json.dumps(pd))
    from app.access.profiles import Perfil
    out = dash_mod.get_period_payload_for_profile(Perfil.SUPERVISOR)
    assert out["agentes_horarios"] == [{"nombre": "Ana Pérez", "entrada": "09:00", "salida": "18:00"}]


def test_el_nombre_viene_de_la_bitacora_para_cruzar_con_los_horarios(server):
    cache = _cache({"88514": {"2026-10-06": _dia(540, 1080)}}); cache["names"] = {"88514": "ANA PEREZ"}
    store.save_cache("conekta", cache)
    assert http().get("/api/checadas/conekta").json()["agentes"][0]["nombre"] == "Ana Pérez"


def test_identificador_opaco_estable_y_distinto_por_persona(monkeypatch):
    a, b = mapping.public_id("conekta", "88514"), mapping.public_id("conekta", "44591")
    assert a != b and a == mapping.public_id("conekta", "88514")
    monkeypatch.setenv("ASISTENCIA_ID_SALT", "otra-clave")
    assert mapping.public_id("conekta", "88514") != a


def test_tolerancia_de_extras_es_15_minutos_por_omision(monkeypatch):
    monkeypatch.delenv("ASISTENCIA_EXTRA_TOL_MIN", raising=False)
    base = {"e": 9 * 60, "s": 9 * 60 + 60 + 480}               # exactamente 8 h laboradas + 1 h de comida
    assert mapping.extra_propia(dict(base)) == 0
    assert mapping.extra_propia({"e": base["e"], "s": base["s"] + 15}) == 0     # 15 min no cuentan
    assert mapping.extra_propia({"e": base["e"], "s": base["s"] + 16}) == 16    # más de 15 min cuentan completos
