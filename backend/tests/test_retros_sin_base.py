"""Las retros guardan, se quitan y se vigilan SIN la base `bitacora` (almacén propio: SQLite de las guardias o EVIDENCIA_DB_URL)."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select

from app.bitacora import db, retro_avisos, retros_migrar, store
from app.bitacora.models import dash_retro, metadata
from app.main import app
from app.notify import mailer
from app.routers import bitacora as rb
from tests.test_asistencia import session_cookie


@pytest.fixture()
def sin_base(tmp_path, monkeypatch):
    for v in ("BITACORA_DB_URL", "RETROS_DB_URL", "EVIDENCIA_DB_URL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("ASISTENCIA_DATA_DIR", str(tmp_path))
    db.reset()
    yield tmp_path
    db.reset()


def cli(perfil="Supervisor", correo="sup@example.com"):
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie(correo=correo, perfil=perfil))
    return c


@pytest.fixture()
def correos(monkeypatch):
    out = []
    monkeypatch.setattr(mailer, "notify_recipients", lambda: ["ramses@example.com", "jeremy@example.com"])
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, html=None: (out.append(subject) or (True, "prueba")))
    return out


CALIDAD = {"tipo": "calidad", "no_empleado": 88624, "fecha": "2026-11-06", "datos": {"clave": "cal|88624|2026-11-06", "comentarios": "ok"}}
FALTA = {"no_empleado": 88624, "fecha": "2026-11-03", "clave": "F|Jose Alberto Flores Dueñas|2026-11-03", "tipo": "faltas", "nombre": "Jose Alberto Flores Dueñas", "texto": "falta"}


def test_las_retros_viven_en_el_sqlite_de_las_guardias(sin_base):
    assert not db.activo()
    assert db.retros_url() == "sqlite:///" + str(sin_base / "guardias.db")


def test_guardar_y_listar_retro_de_calidad_sin_base(sin_base):
    c = cli()
    r = c.post("/api/bitacora/retros", json=CALIDAD)
    assert r.status_code == 200, r.text
    assert c.post("/api/bitacora/retros", json=CALIDAD).status_code == 409           # mismo evento: no se duplica
    lista = c.get("/api/bitacora/retros", params={"tipo": "calidad"}).json()["retros"]
    assert len(lista) == 1 and lista[0]["datos"]["firmante"] == "sup@example.com"
    assert c.get("/api/bitacora/estado").status_code == 503                         # cargas, altas y cierre siguen apagados sin la base


def test_quitar_y_restaurar_sin_base(sin_base, correos):
    r = cli().post("/api/bitacora/retros/descartar", json=FALTA)
    assert r.status_code == 200 and r.json()["aviso"] is True
    assert store.clave_resuelta(FALTA["clave"])
    assert cli().post("/api/bitacora/retros/descartar", json=FALTA).status_code == 409
    rid = r.json()["id"]
    assert cli().post(f"/api/bitacora/retros/{rid}/restaurar").status_code == 403    # solo Dirección
    assert cli("Dirección", "jeremy@example.com").post(f"/api/bitacora/retros/{rid}/restaurar").status_code == 200
    assert not store.clave_resuelta(FALTA["clave"])


def test_vigilancia_de_48_horas_sin_base(sin_base, correos, monkeypatch):
    mx0 = retro_avisos.TZ
    monkeypatch.setattr(retro_avisos, "_ahora", lambda a=None: a or dt.datetime(2026, 11, 4, 9, tzinfo=mx0))      # el reloj de la tarea de fondo del reporte
    item = {"key": FALTA["clave"], "no_empleado": 88624, "nombre": FALTA["nombre"], "tipo": "faltas", "fecha": "2026-11-03", "texto": "falta"}
    assert cli().post("/api/bitacora/retros/pendientes", json={"completo": True, "items": [item]}).status_code == 200
    mx = retro_avisos.TZ
    assert retro_avisos.revisar(ahora=dt.datetime(2026, 11, 5, 12, tzinfo=mx)) == 0
    assert retro_avisos.revisar(ahora=dt.datetime(2026, 11, 6, 1, tzinfo=mx), enviar=lambda v, a: True) == 1


def test_la_pagina_trae_retros_aunque_no_haya_base(sin_base):
    cli().post("/api/bitacora/retros", json=CALIDAD)
    p = rb.para_pagina({"correo": "sup@example.com", "nombre": "Prueba", "perfil": "Supervisor"})
    assert p["activo"] is False and p["retros_ok"] is True
    assert len(p["retros"]["calidad"]) == 1 and p["retro_desde"] == "2026-11-02"


def test_un_agente_no_puede_usar_las_retros(sin_base):
    assert cli("Agente", "a@example.com").post("/api/bitacora/retros", json=CALIDAD).status_code == 403


def test_migrar_al_crear_la_base_bitacora(sin_base, tmp_path, monkeypatch):
    cli().post("/api/bitacora/retros", json=CALIDAD)
    cli().post("/api/bitacora/retros/descartar", json=FALTA)
    destino = "sqlite:///" + str(tmp_path / "bitacora.db")
    metadata.create_all(create_engine(destino))
    seco = retros_migrar.migrar(destino_url=destino, aplicar=False)
    assert seco["origen"] == 2 and seco["copiadas"] == 2
    ok = retros_migrar.migrar(destino_url=destino, aplicar=True)
    assert ok["copiadas"] == 2
    again = retros_migrar.migrar(destino_url=destino, aplicar=True)
    assert again["copiadas"] == 0 and again["ya_estaban"] == 2                        # se puede repetir sin duplicar
    with create_engine(destino).connect() as c:
        assert len(c.execute(select(dash_retro)).all()) == 2
