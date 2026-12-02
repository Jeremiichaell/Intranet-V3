"""Parche 19.0.3: la capa de cargas no cierra tickets «En Espera», y los CHECK de aux_evento traen todos los estados."""
import datetime as dt
import os
import re

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.auxiliares import store
from app.bitacora import overlay
from app.data import pipeline as p
from tests.test_campanas import base  # noqa: F401  (fixture con la base de campañas)
from tests.test_guardia import entorno  # noqa: F401

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEAD = ['Fecha de Recepción', 'Folio de Ticket (Conekta)', 'Estatus del Ticket', 'Fecha de Cierre', 'Hora de Cierre', 'Fecha Fin',
        'Fecha Primer contacto', 'Respuesta final minutos']
IX = {h: i for i, h in enumerate(HEAD)}


def _carga(est):
    return {"fecha": "2026-12-01", "hora": "15:26", "fpc": "2026-12-01", "hpc": "15:39", "fcie": "2026-12-01", "hcie": "16:33", "folio": "10", "nom": "Ana",
            "tipo": "Experts/SMB", "sub": "Tema", "est": est}


def test_capa_en_espera_con_fecha_no_se_cierra_pero_calcula_respuesta_final():
    r = overlay.fila_ticket(HEAD, IX, _carga("En Espera"))
    assert r[IX['Fecha de Cierre']] is None and r[IX['Hora de Cierre']] is None
    assert r[IX['Respuesta final minutos']] == 54                          # se mide hasta el último toque, como en el Excel
    assert r[IX['Fecha Fin']] == dt.datetime(2026, 12, 1, 16, 33)


def test_capa_escalado_tampoco_se_cierra_y_resuelto_si():
    assert overlay.fila_ticket(HEAD, IX, _carga("Escalado"))[IX['Fecha de Cierre']] is None
    assert overlay.fila_ticket(HEAD, IX, _carga("Resuelto"))[IX['Fecha de Cierre']] == dt.datetime(2026, 12, 1)


def test_capa_con_layout_nuevo_deja_el_pendiente_abierto():
    head = ['Estatus', 'ID', 'Fecha Asignacion', 'Agente', 'Fecha inicio', 'Fecha Primer contacto', 'Fecha Fin', 'Hora de asignacion', 'Fecha de cierre',
            'Hora de cierre', 'Tipificacion', '1er contacto en segundos', 'Respuesta final minutos']
    ix = {h: i for i, h in enumerate(head)}
    r = overlay.fila_ticket(head, ix, _carga("En Espera"))
    assert r[ix['Fecha de cierre']] is None and r[ix['Respuesta final minutos']] == 54


# ---------------------------------------------------------------- CHECK de aux_evento
def _sqls_estados():
    t = open(os.path.join(RAIZ, "10_aux_evento_estados.sql"), encoding="utf-8").read() if os.path.exists(os.path.join(RAIZ, "10_aux_evento_estados.sql")) else None
    return t


def test_el_modelo_declara_los_check_y_sqlite_los_hace_cumplir():
    eng = create_engine("sqlite://")
    store.Base.metadata.create_all(eng, tables=[store.Evento.__table__])
    ahora = dt.datetime(2026, 12, 2, 9, 0)

    def alta(estado, modo="home"):
        with eng.begin() as c:
            c.execute(store.Evento.__table__.insert().values(campana="x", num="1", nombre="A", fecha="2026-12-02", estado=estado, modo=modo, ini=ahora, latido=ahora, origen="agente"))
    for e in store.ESTADOS:                                               # todo estado que el código puede escribir cabe en la base
        alta(e)
    for m in store.MODOS:
        alta("on", m)
    with pytest.raises(IntegrityError):
        alta("zzz")
    with pytest.raises(IntegrityError):
        alta("on", "xx")


def test_el_sql_de_produccion_trae_los_mismos_estados_que_el_codigo():
    t = _sqls_estados()
    if t is None:
        pytest.skip("10_aux_evento_estados.sql vive en la raíz del zip del parche")
    bloque = t.split("-- ===== PostgreSQL =====")[1].split("-- ===== SQL Server =====")[0]
    est = re.search(r"aux_evento_estado_check\s+CHECK \(estado IN \(([^)]*)\)\)", bloque).group(1)
    mod = re.search(r"aux_evento_modo_check\s+CHECK \(modo IN \(([^)]*)\)\)", bloque).group(1)
    assert re.findall(r"'(\w+)'", est) == list(store.ESTADOS)
    assert re.findall(r"'(\w+)'", mod) == list(store.MODOS)


# ---------------------------------------------------------------- Asistencia: incidencia «Baja del proyecto»
def test_baja_se_registra_por_persona_y_se_quita():
    from tests.test_asistencia import client
    c = client("Supervisor")
    r = c.post("/api/asistencia/conekta/incidencia", json={"agentes": ["Ana Pérez"], "desde": "2026-10-26", "hasta": "2026-10-28", "codigo": "BAJA", "motivo": "Renuncia"})
    assert r.status_code == 200
    assert r.json()["dataset"]["agents"][0]["days"] == {"2026-10-26": "BAJA", "2026-10-27": "BAJA", "2026-10-28": "BAJA"}
    dos = c.post("/api/asistencia/conekta/incidencia", json={"agentes": ["Ana Pérez", "Luis Gómez"], "desde": "2026-10-26", "codigo": "BAJA"})
    assert dos.status_code in (400, 422)                                   # la baja es individual
    q = c.post("/api/asistencia/conekta/incidencia", json={"agentes": ["Ana Pérez"], "desde": "2026-10-26", "hasta": "2026-10-28", "codigo": None})
    assert q.status_code == 200


# ---------------------------------------------------------------- Liderazgo y administración visible para el supervisor
def test_supervisor_ve_liderazgo_y_solo_pide_sus_propias_vacaciones(base, monkeypatch):
    from app.asistencia import store as astore
    monkeypatch.setattr(astore, "VAC_ANTICIPACION_DIAS", 14)
    from tests.test_campanas import FILAS, cl, crear
    assert crear().status_code == 200                                      # Daniel Rivera (supervisor) y Laura Salas (TL) entran a Liderazgo
    daniel = cl("daniel.rivera@grupocsi.com", "Supervisor")
    lis = daniel.get("/api/campanas/lideres").json()["lideres"]
    assert {x["emp"] for x in lis} == {"200001", "200002"}
    assert [x["emp"] for x in lis if x["yo"]] == ["200001"]                # sabe cuál es él; no se entregan correos
    assert all("mail" not in x for x in lis)
    futuro = (dt.date.today() + dt.timedelta(days=20)).isoformat()
    url = "/api/asistencia/lider/incidencia"
    ok = daniel.post(url, json={"agentes": ["Rivera Molina Daniel"], "desde": futuro, "hasta": futuro, "codigo": "V"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["dataset"]["agents"][0]["days"][futuro] == "V"
    # a otra persona, o con otro código, o varias personas: no
    assert daniel.post(url, json={"agentes": ["Salas Vega Laura"], "desde": futuro, "codigo": "V"}).status_code == 403
    assert daniel.post(url, json={"agentes": ["Rivera Molina Daniel"], "desde": futuro, "codigo": "D"}).status_code == 403
    assert daniel.post(url, json={"agentes": ["Rivera Molina Daniel"], "desde": futuro, "codigo": None}).status_code == 403
    assert daniel.post(url, json={"agentes": ["Rivera Molina Daniel", "Salas Vega Laura"], "desde": futuro, "codigo": "V"}).status_code == 403
    # los 14 días de anticipación se exigen igual
    pronto = (dt.date.today() + dt.timedelta(days=3)).isoformat()
    assert daniel.post(url, json={"agentes": ["Rivera Molina Daniel"], "desde": pronto, "codigo": "V"}).status_code == 400
    # nada más de Liderazgo: ni cargas ni histórico
    assert daniel.post("/api/asistencia/lider/export", json={}).status_code == 403
    assert daniel.delete("/api/asistencia/lider").status_code == 403
    # un supervisor que no es de Liderazgo no puede pedir por nadie
    otro = cl("otro.sup@example.com", "Supervisor")
    assert otro.post(url, json={"agentes": ["Rivera Molina Daniel"], "desde": futuro, "codigo": "V"}).status_code == 403
    # Dirección sigue pudiendo todo
    assert cl().post(url, json={"agentes": ["Salas Vega Laura"], "desde": pronto, "codigo": "D"}).status_code == 200


def test_formato_rh_reparte_paterno_materno_y_nombres():
    """Corre la función `partes` del dashboard con Node (si no está instalado, se omite)."""
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("Node no está instalado")
    html = open(os.path.join(RAIZ, "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    i = html.index("var PARTICULAS")
    j = html.index("window.__formatoRH = {", i)
    trozo = html[i:j]
    trozo = trozo[:trozo.rindex("}")] if False else trozo
    js = trozo + """
const casos = {"Flores Dueñas Jose Alberto": ["Flores", "Dueñas", "Jose Alberto"], "Gonzalez Lopez Gabriela": ["Gonzalez", "Lopez", "Gabriela"],
  "Santa Rosa Castro David": ["Santa Rosa", "Castro", "David"], "De la Cruz Pérez Ana María": ["De la Cruz", "Pérez", "Ana María"], "Soto Ana": ["Soto", "", "Ana"]};
const out = {}; for (const k in casos) { const q = partes(k); out[k] = [q.p, q.m, q.n]; }
console.log(JSON.stringify([out, casos]));
"""
    r = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    import json
    out, casos = json.loads(r.stdout)
    assert out == casos


# ---------------------------------------------------------------- correcciones de incidencias del agente
def test_agente_pide_correccion_y_supervisor_la_resuelve(base):
    from app.asistencia import correcciones, store as astore
    from tests import test_campanas as tcam
    from tests import test_equipo_conekta as teq
    from tests.test_parche_18_24 import _http_agente
    tcam.crear()
    c = _http_agente("200003", "Ana Lucía Soto")
    hoy = correcciones.hoy_local()
    d = (hoy - dt.timedelta(days=2)).isoformat()
    assert c.post("/api/agente/correcciones", json={"fecha": d, "pedido": "AM", "motivo": "x"}).status_code == 400            # motivo muy corto
    assert c.post("/api/agente/correcciones", json={"fecha": (hoy + dt.timedelta(days=2)).isoformat(), "pedido": "AM", "motivo": "sí llegué a tiempo"}).status_code == 400
    r = c.post("/api/agente/correcciones", json={"fecha": d, "pedido": "AM", "motivo": "sí llegué a tiempo, falló el checador"})
    assert r.status_code == 200 and r.json()["items"][0]["estado"] == "pendiente"
    assert c.post("/api/agente/correcciones", json={"fecha": d, "pedido": "AM", "motivo": "otra vez lo mismo"}).status_code == 400    # una por día
    sup = tcam.cl("sup@example.com", "Supervisor")
    av = sup.get("/api/vacaciones/avisos").json()
    cp = av["campanas"][0]["correcciones"]["pendientes"]
    assert len(cp) == 1 and cp[0]["pedido"] == "AM" and av["total_pendientes"] >= 1
    camp, cid = av["campanas"][0]["campana"], cp[0]["id"]
    # solo revisar: el supervisor tiene que elegir
    r2 = c.post("/api/agente/correcciones", json={"fecha": (hoy - dt.timedelta(days=3)).isoformat(), "pedido": "REV", "motivo": "no estoy de acuerdo"}).json()
    rid = [x for x in r2["items"] if x["pedido"] == "REV"][0]["id"]
    assert sup.post(f"/api/correcciones/{camp}/{rid}/resolver", json={}).status_code == 400
    assert sup.post(f"/api/correcciones/{camp}/{rid}/rechazar", json={"motivo": "Sí fue retardo"}).status_code == 200
    assert sup.post(f"/api/correcciones/{camp}/{cid}/resolver", json={}).status_code == 200
    assert astore.load(camp)["agents"][0]["days"][d] == "AM"
    assert sup.post(f"/api/correcciones/{camp}/{cid}/resolver", json={}).status_code == 400                                   # ya resuelta
    est = {x["id"]: x for x in c.get("/api/agente/correcciones").json()["items"]}
    assert est[cid]["estado"] == "aprobada" and est[rid]["estado"] == "rechazada" and est[rid]["nota"] == "Sí fue retardo"
    # un agente no ve ni retira lo de otro y no puede resolver
    assert c.post(f"/api/correcciones/{camp}/{cid}/resolver", json={}).status_code in (401, 403)


def test_kpis_diarios_promedian_por_fecha_de_inicio():
    from datetime import datetime
    th = ['Fecha de Recepción', 'Nombre del Agente', 'Fecha inicio', '1er contacto en segundos', 'Respuesta final minutos']
    tix = {h: i for i, h in enumerate(th)}
    # recepción el 1 pero empezó a trabajarlo el 2: cuenta en el día 2
    trows = [(datetime(2026, 12, 1), 'Ana', datetime(2026, 12, 2, 9, 0), 60, 10.0), (datetime(2026, 12, 2), 'Ana', datetime(2026, 12, 2, 10, 0), 120, 20.0)]
    kh = ['Fecha', 'Nombre del Agente', '1ª Respuesta (seg)', 'Respuesta Final (min)']
    kix = {h: i for i, h in enumerate(kh)}
    krows = []
    p.integra_tiempos_kpi(kh, kix, krows, tix, trows)
    assert len(krows) == 1 and krows[0][0] == datetime(2026, 12, 2) and krows[0][2] == 90.0 and krows[0][3] == 15.0


def test_bajas_de_equipo_solo_las_ve_direccion(base):
    from tests import test_campanas as tcam
    tcam.crear()
    d = tcam.cl()
    r = d.post("/api/campanas/getnetonboarding/baja", json={"emp": "200004", "fecha": "2026-11-02", "motivo": "Renuncia voluntaria"})
    assert r.status_code == 200
    assert any(x.get("baja") for x in d.get("/api/campanas/getnetonboarding/personal").json()["personal"])
    sup = tcam.cl("sup@example.com", "Supervisor").get("/api/campanas/getnetonboarding/personal").json()["personal"]
    assert sup and not any(x.get("baja") for x in sup) and all(x["emp"] != "200004" for x in sup)
