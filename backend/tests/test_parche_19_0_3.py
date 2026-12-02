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
