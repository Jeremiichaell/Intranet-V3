"""Parche 19.2.0: Mis pendientes y Mis KPIs del agente, con datos de la bitácora; lo que marca el agente se cruza con Pendientes y Producción."""
import datetime as dt
import json
import os

import pytest
from fastapi.testclient import TestClient

from app.auxiliares import pendientes as pend
from app.data import pipeline as P
from app.main import app
from tests.test_asistencia import session_cookie

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEAD = json.load(open(os.path.join(BASE, "tests", "bitacora_headers.json")))
TK_H, KP_H = HEAD["Tickets Diarios"], HEAD["KPIs Diarios"]
TK_I, KP_I = {h: i for i, h in enumerate(TK_H)}, {h: i for i, h in enumerate(KP_H)}
ANA, KARLA = "Ramirez Soto Ana Lucia", "Mendoza Rios Karla Sofia"
HOY = dt.datetime.now(pend.TZ).date()


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ASISTENCIA_DATA_DIR", str(tmp_path))
    yield


def tk(folio, ag, est, recibido=None, cierre=None, sub="Tema", nota=None):
    r = [None] * len(TK_H)
    f = recibido or dt.datetime.combine(HOY - dt.timedelta(days=3), dt.time())
    r[TK_I["Fecha de Llegada del Ticket"]] = r[TK_I["Fecha de Recepción"]] = f
    r[TK_I["Folio de Ticket (Conekta)"]], r[TK_I["Nombre del Agente"]] = folio, ag
    r[TK_I["Subcategoría de Cierre"]], r[TK_I["Estatus del Ticket"]], r[TK_I["Fecha de Cierre"]] = sub, est, cierre
    r[TK_I["Categoría (auto)"]], r[TK_I["SLA Esperado (auto)"]], r[TK_I["Notas"]] = "Pagos", "72 hrs hábiles", nota
    return tuple(r)


def kp(fecha, ag, cal, cs, r1, rf):
    r = [None] * len(KP_H)
    r[KP_I["Fecha"]], r[KP_I["Nombre del Agente"]] = fecha, ag
    r[KP_I["Calidad (%)"]], r[KP_I["CSAT (%)"]], r[KP_I["1ª Respuesta (seg)"]], r[KP_I["Respuesta Final (min)"]] = cal, cs, r1, rf
    return tuple(r)


@pytest.fixture()
def libro(monkeypatch):
    """Una bitácora en memoria con tickets de Ana y de Karla y KPIs de varios días."""
    from app.data import pendientes_export as X
    filas = [tk(101, ANA, "En Espera", nota="espera al comercio"), tk(102, ANA, "Escalado"), tk(103, ANA, "Resuelto", cierre=dt.datetime.combine(HOY, dt.time())),
             tk(201, KARLA, "En Espera")]
    ayer = dt.datetime.combine(HOY, dt.time()) - dt.timedelta(days=1)
    kpis = [kp(ayer, ANA, 90.0, 92.0, 600, 100), kp(ayer, KARLA, 96.0, 94.0, 700, 90),
            kp(ayer - dt.timedelta(days=45), ANA, 80.0, 85.0, 900, 130)]
    c = {"mt": 1, "t": 9e18, "tk": (TK_H, TK_I, filas), "kpi": (KP_H, KP_I, kpis), "P": P, "X": X}
    monkeypatch.setattr(pend, "_libro", lambda: c)
    monkeypatch.setattr(pend, "_nombre_de", lambda num: {"9001": ANA, "9007": KARLA}.get(num, ""))
    return c


def test_el_agente_ve_solo_sus_pendientes_abiertos(libro):
    r = pend.pendientes("9001")
    assert [t["folio"] for t in r["pendientes"]] == ["101", "102"]
    assert r["conteo"] == {"espera": 1, "cerrados": 0, "escalados": 1}
    assert r["pendientes"][0]["nota"] and r["pendientes"][0]["dias"] >= 1
    assert [t["folio"] for t in pend.pendientes("9007")["pendientes"]] == ["201"]


def test_cerrar_exige_comentario_y_solo_tickets_propios(libro):
    with pytest.raises(pend.Error):
        pend.marcar("9001", [{"folio": "101", "estado": "cerrado", "comentario": ""}])
    with pytest.raises(pend.Error):
        pend.marcar("9001", [{"folio": "201", "estado": "cerrado", "comentario": "no es mío"}])   # es de Karla
    with pytest.raises(pend.Error):
        pend.marcar("9001", [{"folio": "101", "estado": "otro", "comentario": "algo"}])
    assert pend.marcas() == {}


def test_cerrado_sale_de_la_lista_y_cuenta_en_el_contador(libro):
    r = pend.marcar("9001", [{"folio": "101", "estado": "cerrado", "comentario": "Cliente confirmó"}])
    assert [t["folio"] for t in r["pendientes"]] == ["102"]
    assert r["conteo"] == {"espera": 0, "cerrados": 1, "escalados": 1}
    assert r["enviados"][0]["folio"] == "101" and r["enviados"][0]["estado"] == "cerrado"
    m = pend.marcas()["101"]
    assert m["num"] == "9001" and m["nombre"] == ANA and m["previo"] == "En Espera" and m["com"] == "Cliente confirmó"


def test_escalar_y_dejar_en_espera_cambian_el_estatus_que_ve_el_agente(libro):
    pend.marcar("9001", [{"folio": "101", "estado": "escalado", "comentario": "Pasa a Finanzas"}, {"folio": "102", "estado": "espera", "comentario": "Regresó"}])
    r = pend.pendientes("9001")
    est = {t["folio"]: t["est"] for t in r["pendientes"]}
    assert est == {"101": "Escalado", "102": "En Espera"} and r["conteo"]["escalados"] == 1


def test_aplicar_cruza_con_la_bitacora_sin_contar_dos_veces(libro):
    pend.marcar("9001", [{"folio": "101", "estado": "cerrado", "comentario": "ya quedó"}, {"folio": "102", "estado": "espera", "comentario": "sigue abierto"}])
    head, ix, rows = libro["tk"]
    rows = list(rows)
    n = pend.aplicar(ix, rows)
    por = {r[ix["Folio de Ticket (Conekta)"]]: r for r in rows}
    assert por[101][ix["Estatus del Ticket"]] == "Resuelto" and por[101][ix["Fecha de Cierre"]] is not None
    assert por[102][ix["Estatus del Ticket"]] == "En Espera" and n == 2
    abiertos = [r for r in rows if P.es_abierto_al_corte(r, ix, HOY, True)]
    assert sorted(r[ix["Folio de Ticket (Conekta)"]] for r in abiertos) == [102, 201]        # el cerrado por el agente ya no cuenta como pendiente
    # si la bitácora ya trae el cierre, la marca no vuelve a tocar nada
    ya = [tk(101, ANA, "Resuelto", cierre=dt.datetime.combine(HOY, dt.time()))]
    assert pend.aplicar(ix, ya) == 0 and ya[0][ix["Estatus del Ticket"]] == "Resuelto"


def test_aplicar_sin_marcas_no_hace_nada(libro):
    head, ix, rows = libro["tk"]
    antes = list(rows)
    assert pend.aplicar(ix, rows) == 0 and list(rows) == antes


def test_folio_se_normaliza():
    assert pend.fol(48213) == pend.fol(48213.0) == pend.fol("48213") == pend.fol(" 48213.0 ") == "48213" and pend.fol(None) == ""


def test_kpis_del_agente_con_promedio_del_equipo_e_historia(libro):
    r = pend.kpis("9001")
    mes = r["periodos"]["mes"]
    assert mes["k"]["calidad"]["v"] is not None and mes["k"]["csat"]["eq"] is not None
    hoy = r["periodos"]["hoy"]["k"]
    assert hoy["calidad"] == {"v": 90.0, "eq": 93.0}          # el agente y el promedio de Ana y Karla ese día
    assert hoy["r1"] == {"v": 600, "eq": 650} and hoy["rf"] == {"v": 100, "eq": 95}
    assert [h["v"] for h in r["hist"]["calidad"]][-1] == 90.0 and len(r["hist"]["calidad"]) == 2   # dos meses con datos suyos
    assert r["periodos"]["hoy"]["tk"] == 0 or r["periodos"]["hoy"]["N"] >= r["periodos"]["hoy"]["tk"]


def test_kpis_sin_datos_del_agente(libro, monkeypatch):
    r = pend.kpis("9999")
    assert r["periodos"]["hoy"]["k"]["calidad"]["v"] is None and r["periodos"]["hoy"]["k"]["calidad"]["eq"] == 93.0


def test_la_descarga_dice_si_la_bitacora_ya_trae_el_cierre(libro):
    pend.marcar("9001", [{"folio": "101", "estado": "cerrado", "comentario": "ya quedó"}, {"folio": "102", "estado": "espera", "comentario": "sigue abierto"}])
    cols, filas = pend.descarga_filas()
    assert cols[-1] == "Ya cruzado en la bitácora"
    por = {f[0]: f for f in filas}
    assert por["101"][5] == "Cerrado" and por["101"][-1] == "No" and por["102"][-1] == "—"
    assert pend.descarga_xlsx()[:2] == b"PK"


def _cliente(correo, perfil="Supervisor"):
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie(correo=correo, perfil=perfil))
    return c


def test_solo_quien_esta_autorizado_baja_el_excel(libro, monkeypatch):
    monkeypatch.delenv("PENDIENTES_CIERRES_CORREOS", raising=False)
    assert _cliente("cualquiera@grupocsi.com").get("/api/bitacora/cierres-agentes.xlsx").status_code == 403
    assert TestClient(app, base_url="https://testserver").get("/api/bitacora/cierres-agentes.xlsx").status_code == 401
    assert _cliente("ramses.sanchez@grupocsi.com").get("/api/bitacora/cierres-agentes.xlsx").status_code == 200
    for c in ("mariana.ramirez@grupocsi.com", "adrian.vazquez@grupocsi.com"):
        assert _cliente(c).get("/api/bitacora/cierres-agentes.xlsx").status_code == 200
    monkeypatch.setenv("PENDIENTES_CIERRES_CORREOS", "adrian@grupocsi.com,mariana@grupocsi.com")
    r = _cliente("Adrian@grupocsi.com").get("/api/bitacora/cierres-agentes.xlsx?desde=2026-01-01&hasta=2026-12-31")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert _cliente("adrian@grupocsi.com").get("/api/bitacora/cierres-agentes.xlsx?desde=mal").status_code == 422


def test_un_agente_no_baja_el_excel_ni_entra_a_las_rutas_de_otros(libro):
    c = TestClient(app, base_url="https://testserver")
    assert c.get("/api/bitacora/cierres-agentes.xlsx").status_code in (401, 403)
    assert c.get("/api/auxiliares/mis-pendientes").status_code in (401, 403)
    assert c.get("/api/auxiliares/mis-kpis").status_code in (401, 403)


def _html(n):
    return open(os.path.join(BASE, "app", "frontend", n), encoding="utf-8").read()


def test_la_pantalla_usa_los_datos_reales_y_no_los_de_ejemplo():
    h = _html("auxiliares.html")
    for ruta in ("/api/auxiliares/mis-pendientes", "/api/auxiliares/mis-pendientes/marcar", "/api/auxiliares/mis-kpis"):
        assert ruta in h
    assert "CNK-48213" not in h and "Datos de ejemplo" not in h                            # ya no queda nada inventado
    for t in ("Pendientes al día", "Cerrados hoy", "Siguen escalados", "Qué trabajar", "Lo que sumas", "Tu mejor mes", "Tu mes más bajo"):
        assert t in h


def test_el_historial_trae_la_descarga_para_los_autorizados():
    h = _html("dashboard.html")
    for t in ("cierres-agentes.xlsx", "puede_cierres", "cierres-go", "data-solo-cierres"):
        assert t in h
    assert 'class="alv-card keep" id="tkdl-card"' in h and 'class="alv-card keep" id="cierres-card"' in h      # los autorizados ven las dos descargas


def test_los_autorizados_bajan_tambien_la_bitacora_de_tickets_de_los_agentes():
    for correo in ("mariana.ramirez@grupocsi.com", "adrian.vazquez@grupocsi.com", "ramses.sanchez@grupocsi.com"):
        r = _cliente(correo).get("/api/auxiliares/conekta/tickets/concentrado.csv")
        assert r.status_code in (200, 404)          # 404 solo si Auxiliares no está activo en el entorno de pruebas; nunca 401/403


def test_si_la_bitacora_falla_la_pantalla_no_esconde_Mis_KPIs():
    h = _html("auxiliares.html")
    assert "arma(null," in h and "e.status===404||e.status===401||e.status===403" not in h        # con cualquier fallo se muestra con aviso; la pestaña no se esconde
    assert 'data-vista="kpi" aria-selected="false" hidden' not in h


def test_el_servidor_dice_que_parche_corre():
    r = TestClient(app, base_url="https://testserver").get("/api/version")
    assert r.status_code == 200 and r.json()["parche"] == "19.3.0" and r.json()["mis_kpis"] is True
    assert "Versión 19.3.0" in _html("auxiliares.html")
