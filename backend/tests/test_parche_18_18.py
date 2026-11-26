"""Parche 18.18: botón «Actualizar datos ahora» (solo Dirección; una a la vez; con espera entre usos)."""
import fcntl
import os
import time

import pytest

from app.cron import ahora
from app.routers import dashboard as rd
from tests.test_retros_sin_base import cli


@pytest.fixture()
def carpeta(tmp_path, monkeypatch):
    monkeypatch.setattr(rd, "PERIOD_DATA_PATH", str(tmp_path / "period_data.json"))
    monkeypatch.delenv("ACTUALIZAR_AHORA_SEG", raising=False)
    lanzadas = []
    monkeypatch.setattr(ahora, "_lanza_real", lambda correo: lanzadas.append(correo))
    return tmp_path, lanzadas


def _dir():
    return cli("Dirección", "jeremy.resendiz@grupocsi.com")


def test_solo_direccion_lo_pide_y_lo_consulta(carpeta):
    _, lanzadas = carpeta
    sup = cli("Supervisor", "sup@example.com")
    assert sup.post("/api/period-data/actualizar").status_code == 403
    assert sup.get("/api/period-data/actualizar").status_code == 403
    assert lanzadas == []
    from fastapi.testclient import TestClient
    from app.main import app
    assert TestClient(app, base_url="https://testserver").post("/api/period-data/actualizar").status_code == 401


def test_dirección_la_pide_y_queda_quien_la_pidio(carpeta):
    _, lanzadas = carpeta
    r = _dir().post("/api/period-data/actualizar")
    assert r.status_code == 202 and r.json()["ok"] is True
    assert lanzadas == ["jeremy.resendiz@grupocsi.com"]
    e = _dir().get("/api/period-data/actualizar").json()
    assert e["estado"] == "corriendo" and e["corriendo"] is True and e["correo"] == "jeremy.resendiz@grupocsi.com" and 0 < e["espera"] <= 120


def test_espera_entre_usos_y_se_puede_quitar(carpeta, monkeypatch):
    _, lanzadas = carpeta
    assert _dir().post("/api/period-data/actualizar").status_code == 202
    r = _dir().post("/api/period-data/actualizar")
    assert r.status_code == 429 and "volver a pedirla" in r.json()["detail"] and int(r.headers["Retry-After"]) > 0
    assert len(lanzadas) == 1
    monkeypatch.setenv("ACTUALIZAR_AHORA_SEG", "0")
    assert _dir().post("/api/period-data/actualizar").status_code == 202
    assert len(lanzadas) == 2


def test_pasada_la_espera_se_puede_pedir_otra_vez(carpeta):
    _, lanzadas = carpeta
    t0 = time.time() - 500
    assert ahora.pedir("a@x.com", ahora=t0)["estado"] == "iniciada"
    assert ahora.pedir("b@x.com")["estado"] == "iniciada"
    assert lanzadas == ["a@x.com", "b@x.com"]


def test_no_se_encima_con_una_actualizacion_en_marcha(carpeta, monkeypatch):
    tmp, lanzadas = carpeta
    monkeypatch.setenv("ACTUALIZAR_AHORA_SEG", "0")
    f = open(tmp / ".refresh.lock", "w")                    # el candado que toma daily_refresh mientras corre (también el timer de cada hora)
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        r = _dir().post("/api/period-data/actualizar")
        assert r.status_code == 409 and "Ya se está actualizando" in r.json()["detail"]
        assert lanzadas == [] and _dir().get("/api/period-data/actualizar").json()["corriendo"] is True
    finally:
        fcntl.flock(f, fcntl.LOCK_UN)
        f.close()
    assert _dir().post("/api/period-data/actualizar").status_code == 202


def test_si_no_se_pudo_lanzar_se_avisa_y_no_queda_corriendo(carpeta, monkeypatch):
    def mal(correo):
        raise OSError("sin python")
    monkeypatch.setattr(ahora, "_lanza_real", mal)
    with pytest.raises(OSError):
        ahora.pedir("a@x.com")
    e = ahora.estado()
    assert e["estado"] == "fallo" and e["corriendo"] is False


def test_el_archivo_dice_corriendo_pero_nadie_lo_ejecuta_se_da_por_terminado(carpeta):
    ahora.pedir("a@x.com", ahora=time.time() - 300)
    e = ahora.estado()
    assert e["corriendo"] is False and e["estado"] == "sin_confirmar"


def test_la_version_viaja_con_el_estado(carpeta):
    tmp, _ = carpeta
    (tmp / "period_data.json").write_text("{}")
    assert _dir().get("/api/period-data/actualizar").json()["version"] == rd.data_version() != ""


def test_el_lanzamiento_real_corre_daily_refresh_y_anota_el_resultado(carpeta, monkeypatch):
    tmp, _ = carpeta
    monkeypatch.undo()
    monkeypatch.setattr(rd, "PERIOD_DATA_PATH", str(tmp / "period_data.json"))
    llamadas = []

    class P:
        returncode = 0

        def communicate(self, timeout=None):
            return "listo", None
    monkeypatch.setattr(ahora.subprocess, "Popen", lambda cmd, **kw: (llamadas.append(cmd) or P()))
    r = ahora.pedir("a@x.com")
    assert r["estado"] == "iniciada"
    for _ in range(50):                                      # el hilo anota el resultado al terminar
        if ahora._leer().get("estado") == "ok":
            break
        time.sleep(0.05)
    assert ahora._leer()["estado"] == "ok" and llamadas[0][-2:] == ["-m", "app.cron.daily_refresh"]
