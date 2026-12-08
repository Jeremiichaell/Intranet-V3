"""Cargas por plantilla sobre la base `bitacora` (SQLite en pruebas): validar, confirmar, mezclar con el Excel, deshacer, altas, cierre."""
import datetime as dt
import json
import os

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.bitacora import db, models, overlay, store, validar
from app.data import pipeline as P
from app.main import app
from app.routers import dashboard as dash
from tests.test_asistencia import session_cookie

JEREMY = "jeremy.resendiz@grupocsi.com"
HEADERS = json.load(open(os.path.join(os.path.dirname(__file__), "bitacora_headers.json"), encoding="utf-8"))


def _libro(ruta):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for n, h in HEADERS.items():
        ws = wb.create_sheet(n)
        ws.append(h)
    D = dt.datetime
    A = wb["Agentes"]
    A.append([88624, "Jose Alberto Flores Dueñas", "Experts/SMB", "09:00 - 18:00", "Sí", D(2024, 1, 1), None, None])
    A.append([89127, "Veronica Marlene Gomez Islas", "Experts/SMB", "09:00 - 18:00", "Sí", D(2024, 1, 1), None, None])
    A.append([99917, "Jorge Armando Garcia Mendez", "Tech Champs", "09:00 - 18:00", "Sí", D(2024, 1, 1), None, None])
    A.append([84356, "Ramses Rangel Sanchez", "Líder de Proyecto", None, "Sí", D(2021, 8, 2), None, None])
    T = wb["Tipificaciones"]
    T.append(["CUENTA", "Estatus de cuenta - Seguimiento", "72 hrs hábiles", "Resuelto"])
    T.append(["INTEGRACIONES", "Panel - Agregar Usuario", None, "Resuelto"])
    K = wb["KPIs Diarios"]
    for dia in (3, 4, 5):
        K.append([D(2026, 10, dia), "Jose Alberto Flores Dueñas", "Experts/SMB", 98, 99, 40, 20, None])
        K.append([D(2026, 10, dia), "Veronica Marlene Gomez Islas", "Experts/SMB", 96, 97, 50, 24, None])
    K.append([D(2026, 10, 5), "Jorge Armando Garcia Mendez", "Tech Champs", 95, 96, 60, 30, None])
    Tk = wb["Tickets Diarios"]
    t = dt.time
    Tk.append([None, D(2026, 10, 5), t(8, 0), D(2026, 10, 5), t(8, 10), 500001, "Jose Alberto Flores Dueñas", "Experts/SMB", "Estatus de cuenta - Seguimiento", "CUENTA", 0, "Resuelto", D(2026, 10, 5), t(9, 0), None])
    Tk.append([None, D(2026, 10, 5), t(8, 0), D(2026, 10, 5), t(8, 20), 500002, "Veronica Marlene Gomez Islas", "Experts/SMB", "Panel - Agregar Usuario", "INTEGRACIONES", 0, "En Espera", None, None, None])
    E = wb["Calidad Interna - Experts"]
    E.append([D(2026, 10, 5), "Jose Alberto Flores Dueñas", "Experts/SMB", 500001] + ["Sí"] * 10 + [100, "Rodrigo", None])
    wb.save(ruta)


@pytest.fixture()
def amb(tmp_path, monkeypatch):
    ruta = tmp_path / "bitacora_actual.xlsx"
    _libro(ruta)
    monkeypatch.setenv("BITACORA_COPY_PATH", str(ruta))
    monkeypatch.setenv("BITACORA_DB_URL", "sqlite:///" + str(tmp_path / "bitacora.db"))
    monkeypatch.setattr(dash, "PERIOD_DATA_PATH", str(tmp_path / "period_data.json"))
    db.reset()
    models.metadata.create_all(db.engine())
    overlay._cache = None if hasattr(overlay, "_cache") else None
    from app.routers import bitacora as rb
    rb._cache.update({"mtime": None, "wb": None})
    P.build_period_data(str(ruta), out_path=str(tmp_path / "period_data.json"))
    yield tmp_path
    db.reset()


def cliente(perfil="Supervisor", correo="sup@example.com"):
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie(correo=correo, perfil=perfil))
    return c


def periodo(tmp, clave):
    return json.load(open(tmp / "period_data.json", encoding="utf-8"))["periods"][clave]


KPI_OK = {"fecha": "2026-10-06", "emp": "88624", "cal": "99", "cs": "100", "r1": "30", "rf": "15"}


def test_sin_base_todo_se_apaga(tmp_path, monkeypatch):
    monkeypatch.delenv("BITACORA_DB_URL", raising=False)
    db.reset()
    r = cliente().get("/api/bitacora/estado")
    assert r.status_code == 503 and r.json()["detail"]["activo"] is False


def test_sin_capa_el_pipeline_da_lo_mismo(amb):
    a = json.load(open(amb / "period_data.json", encoding="utf-8"))
    P.build_period_data(str(amb / "bitacora_actual.xlsx"), out_path=str(amb / "p2.json"), overlay=False)
    b = json.load(open(amb / "p2.json", encoding="utf-8"))
    assert a == b


def test_estado_trae_catalogo_y_folios(amb):
    r = cliente().get("/api/bitacora/estado").json()
    assert {a["emp"] for a in r["agentes"]} == {"88624", "89127", "99917", "84356"}
    assert r["prod"]["pend"]["500002"][1] == "W" and "500001" in r["prod"]["res"]
    assert r["yo"]["es_jeremy"] is False


def test_revisar_valida_en_el_servidor(amb):
    filas = [KPI_OK, {**KPI_OK, "emp": "11111"}, {**KPI_OK, "fecha": "2026-10-05"}, {**KPI_OK, "cal": "120"}]
    r = cliente().post("/api/bitacora/cargas/revisar", json={"modulo": "kpis", "filas": filas}).json()
    assert [f["st"] for f in r["filas"]] == ["ok", "error", "existe", "error"]
    assert r["conteo"]["carg"] == 1


def test_confirmar_cambia_los_numeros_y_deshacer_los_regresa(amb):
    antes = periodo(amb, "2026-10")["kpis"]
    c = cliente()
    r = c.post("/api/bitacora/cargas/confirmar", json={"modulo": "kpis", "archivo": "kpis.xlsx", "filas": [KPI_OK, {**KPI_OK, "emp": "89127", "cal": "50"}]})
    assert r.status_code == 200, r.text
    lote = r.json()["lote"]
    despues = periodo(amb, "2026-10")
    assert "2026-10-06" in json.load(open(amb / "period_data.json"))["periods"]          # apareció el día nuevo
    assert despues["kpis"] != antes
    assert c.post(f"/api/bitacora/lotes/{lote}/deshacer").status_code == 200
    assert periodo(amb, "2026-10")["kpis"] == antes
    assert "2026-10-06" not in json.load(open(amb / "period_data.json"))["periods"]
    assert c.post(f"/api/bitacora/lotes/{lote}/deshacer").status_code == 409            # ya estaba deshecha


def test_actualizar_reemplaza_la_misma_llave(amb):
    c = cliente()
    fila = {"fecha": "2026-10-05", "emp": "88624", "cal": "50", "cs": "50", "r1": "30", "rf": "15"}
    assert c.post("/api/bitacora/cargas/confirmar", json={"modulo": "kpis", "filas": [fila], "dup": "omitir"}).status_code == 409      # ya existe y se omite: nada que cargar
    r = c.post("/api/bitacora/cargas/confirmar", json={"modulo": "kpis", "filas": [fila], "dup": "actualizar"})
    assert r.status_code == 200
    dia = periodo(amb, "2026-10-05")["kpis"]
    assert dia["tiene_datos"] is not False
    assert json.dumps(dia).count("50") > 0


def test_tickets_reemplazan_por_folio(amb):
    c = cliente()
    fila = {"flle": "2026-10-05", "hlle": "08:00", "fecha": "2026-10-05", "hora": "08:20", "folio": "500002", "emp": "89127", "sub": "Panel - Agregar Usuario",
            "est": "Resuelto", "fcie": "2026-10-06", "hcie": "10:00"}
    r = cliente().post("/api/bitacora/cargas/revisar", json={"modulo": "tickets", "filas": [fila]}).json()
    assert r["filas"][0]["st"] in ("ok", "aviso") and r["filas"][0]["previo"] == "pend"
    assert c.post("/api/bitacora/cargas/confirmar", json={"modulo": "tickets", "filas": [fila]}).status_code == 200
    est = cliente().get("/api/bitacora/estado").json()["prod"]
    assert "500002" not in est["pend"] and "500002" in est["res"]


def test_calidad_experts(amb):
    fila = {"fecha": "2026-10-06", "emp": "88624", "tk": "500009", "ev": "84356", **{f"c{i}": "Sí" for i in range(1, 11)}}
    fila["c1"] = "No"
    r = cliente().post("/api/bitacora/cargas/revisar", json={"modulo": "calex", "filas": [fila]}).json()
    assert r["filas"][0]["st"] in ("ok", "aviso"), r
    assert cliente().post("/api/bitacora/cargas/confirmar", json={"modulo": "calex", "filas": [fila]}).status_code == 200
    ev = store.filas_vigentes("calidad")
    assert ev[0]["datos"]["punt"] == 95.0                                             # Bienvenida pesa 5


ALTA = {"emp": "91000", "pat": "Lopez", "mat": "Ruiz", "nom": "Ana Maria", "pos": "Experts/SMB", "ing": "2026-10-05", "ent": "09:00"}


def test_altas_aparecen_en_los_periodos_y_se_pueden_deshacer(amb):
    assert cliente().post("/api/bitacora/cargas/confirmar", json={"modulo": "altas", "filas": [ALTA]}).status_code == 403     # un supervisor no las confirma
    c = cliente("Dirección", JEREMY)
    r = c.post("/api/bitacora/cargas/confirmar", json={"modulo": "altas", "filas": [ALTA]})
    assert r.status_code == 200, r.text
    mes = periodo(amb, "2026-10")
    assert any(x["nombre"] == "Ana Maria Lopez Ruiz" and x["num"] == "91000" for x in mes["produccion"]["agentes"])
    assert any(x["nombre"] == "Ana Maria Lopez Ruiz" for x in mes["calidad"]["ranking"])
    data = json.load(open(amb / "period_data.json"))
    assert any(h["num"] == "91000" for h in data["agentes_horarios"]) and any(n["num"] == "91000" for n in data["agentes_numeros"])
    # ya existe -> segunda vez no carga
    assert c.post("/api/bitacora/cargas/confirmar", json={"modulo": "altas", "filas": [ALTA]}).status_code == 409
    # con el alta ya se le pueden cargar KPIs
    assert cliente().post("/api/bitacora/cargas/revisar", json={"modulo": "kpis", "filas": [{**KPI_OK, "emp": "91000"}]}).json()["filas"][0]["st"] == "ok"
    assert c.post(f"/api/bitacora/lotes/{r.json()['lote']}/deshacer").status_code == 200
    assert not any(x["num"] == "91000" for x in periodo(amb, "2026-10")["produccion"]["agentes"] if "num" in x)


def test_el_nombre_en_el_catalogo_es_paterno_materno_nombres(amb):
    cliente("Dirección", JEREMY).post("/api/bitacora/cargas/confirmar", json={"modulo": "altas", "filas": [ALTA]})
    d = store.filas_vigentes("altas")[0]["datos"]
    assert d["cn"] == "Lopez Ruiz Ana Maria" and d["dn"] == "Ana Maria Lopez Ruiz"
    assert "," not in d["cn"]


def test_historial_solo_jeremy_y_deshacer_solo_lo_propio(amb):
    sup = cliente(correo="sup@example.com")
    lote = sup.post("/api/bitacora/cargas/confirmar", json={"modulo": "kpis", "filas": [KPI_OK]}).json()["lote"]
    r = sup.get("/api/bitacora/historial")
    assert r.status_code == 200 and r.json()["lotes"] == []                      # un supervisor ve solo las campañas dadas de alta donde es supervisor (parche 19.0.6); lo de Conekta sigue siendo de Jeremy
    assert cliente("Dirección", "otra@example.com").get("/api/bitacora/historial").status_code == 403
    assert cliente("Supervisor", "otro@example.com").post(f"/api/bitacora/lotes/{lote}/deshacer").status_code == 403
    jer = cliente("Dirección", JEREMY)
    h = jer.get("/api/bitacora/historial").json()["lotes"]
    assert h[0]["id"] == lote and h[0]["estado"] == "aplicado" and h[0]["por"] == "sup@example.com"
    assert jer.post(f"/api/bitacora/lotes/{lote}/deshacer").status_code == 200
    assert jer.get("/api/bitacora/historial").json()["lotes"][0]["estado"] == "revertido"


def test_agente_no_entra(amb):
    assert cliente("Agente").get("/api/bitacora/estado").status_code == 403


def test_mes_cerrado_bloquea_y_reabrir_lo_permite(amb):
    d = cliente("Dirección", JEREMY)
    assert cliente().post("/api/bitacora/cierres", json={"mes": "2026-10"}).status_code == 403     # Supervisor no cierra
    assert d.post("/api/bitacora/cierres", json={"mes": "2026-10"}).status_code == 200
    r = cliente().post("/api/bitacora/cargas/revisar", json={"modulo": "kpis", "filas": [KPI_OK]}).json()
    assert r["filas"][0]["st"] == "error" and "cerrado" in r["filas"][0]["er"][0]
    assert d.delete("/api/bitacora/cierres/2026-10").status_code == 200
    assert cliente().post("/api/bitacora/cargas/revisar", json={"modulo": "kpis", "filas": [KPI_OK]}).json()["filas"][0]["st"] == "ok"


def test_plantilla_contratada_es_de_direccion(amb):
    assert cliente().get("/api/bitacora/plantilla").status_code == 403
    d = cliente("Dirección", JEREMY)
    assert d.post("/api/bitacora/plantilla", json={"valor": 8}).json()["valor"] == 8
    assert cliente().get("/api/bitacora/estado").json()["plantilla_contratada"] == 8


def test_linea_base_de_meses_cerrados(amb, monkeypatch):
    monkeypatch.setenv("BITACORA_CERRADO_HASTA_MES", "2026-09")
    assert "2026-09" in store.meses_cerrados() and "2026-10" not in store.meses_cerrados()
    r = cliente().post("/api/bitacora/cargas/revisar", json={"modulo": "kpis", "filas": [{**KPI_OK, "fecha": "2026-09-30"}]}).json()
    assert r["filas"][0]["st"] == "error"


def test_validar_calidad_pesos_suman_100():
    assert sum(validar.PESOS_EXPERTS) == 100 and sum(validar.PESOS_TECH) == 100


def test_retros_se_guardan_sin_duplicar_el_evento(amb):
    c = cliente()
    body = {"tipo": "asistencia", "no_empleado": 88624, "fecha": "2026-10-30", "datos": {"clave": "falta|2026-10-29", "hi": "10:00", "hf": "10:20", "coment": "ok"}}
    r = c.post("/api/bitacora/retros", json=body)
    assert r.status_code == 200
    assert c.post("/api/bitacora/retros", json=body).status_code == 409
    lista = c.get("/api/bitacora/retros?tipo=asistencia&no_empleado=88624").json()["retros"]
    assert len(lista) == 1 and lista[0]["datos"]["firmante"] == "sup@example.com"
    assert c.get("/api/bitacora/retros?tipo=calidad").json()["retros"] == []
    assert c.post(f"/api/bitacora/retros/{r.json()['id']}/anular").status_code == 403
    assert cliente("Dirección", JEREMY).post(f"/api/bitacora/retros/{r.json()['id']}/anular").status_code == 200
    assert c.get("/api/bitacora/retros?tipo=asistencia").json()["retros"] == []
    assert c.post("/api/bitacora/retros", json=body).status_code == 200              # anulada: se puede volver a levantar


def test_editar_retro_y_mixto_en_el_estado(amb):
    c = cliente()
    rid = c.post("/api/bitacora/retros", json={"tipo": "calidad", "no_empleado": 44591, "fecha": "2026-10-20", "datos": {"tipo": "calidad", "coment": "a"}}).json()["id"]
    assert c.put(f"/api/bitacora/retros/{rid}", json={"datos": {"tipo": "calidad", "coment": "b"}}).status_code == 200
    got = [x for x in c.get("/api/bitacora/retros?tipo=calidad").json()["retros"] if x["id"] == rid][0]
    assert got["datos"]["coment"] == "b" and got["datos"]["editado_por"]
    assert c.put("/api/bitacora/retros/99999", json={"datos": {}}).status_code == 404
    assert "mixto" in c.get("/api/bitacora/estado").json()["prod"]


def test_no_se_cierra_un_mes_con_tickets_sin_estatus(amb):
    ruta = amb / "period_data.json"
    est = json.load(open(amb / "bitacora_estado.json"))
    est["prod"]["sin"] = {"777001": [88624, "2026-10-06", "9:00", "Panel - Agregar Usuario"]}
    json.dump(est, open(amb / "bitacora_estado.json", "w"))
    d = cliente("Dirección", JEREMY)
    r = d.post("/api/bitacora/cierres", json={"mes": "2026-10"})
    assert r.status_code == 409 and "sin estatus" in r.json()["detail"]
    assert d.post("/api/bitacora/cierres", json={"mes": "2026-09"}).status_code == 200            # otro mes sin problema
