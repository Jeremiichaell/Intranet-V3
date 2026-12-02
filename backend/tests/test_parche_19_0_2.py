"""Parche 19.0.2: acceso de Alan como Dirección y reglas de «En Espera» con Fecha Fin."""
from datetime import datetime

from app.access.profiles import AccessDirectory, Perfil
from app.data import pipeline as p

H = ['Estatus', 'ID', 'Fecha Asignacion', 'Agente', 'Fecha inicio', 'Fecha Primer contacto', 'Fecha Fin', 'Hora de asignacion', 'Fecha de cierre',
     'Hora de cierre', 'Tipificacion', '1er contacto en segundos', 'Respuesta final minutos']


def _filas(*rows):
    idx = {h: i for i, h in enumerate(H)}
    return H, idx, list(rows)


def _fila(estatus, folio, asig, ini, pc, fin):
    return (estatus, folio, asig, 'Ana', ini, pc, fin, None, None, None, 'Tema', None, None)


def test_alan_entra_como_direccion():
    d = AccessDirectory()
    assert d.get_profile("alan.jimenez@grupocsi.com") == Perfil.DIRECCION
    assert d.get_profile("Alan.Jimenez@grupocsi.com") == Perfil.DIRECCION      # sin importar mayúsculas
    assert d.get_profile("otra.persona@grupocsi.com") is None


def test_en_espera_con_fecha_fin_sigue_pendiente_y_calcula_respuesta_final():
    dia = datetime(2026, 12, 1)
    h, idx, rows = p.normaliza_tickets(*_filas(
        _fila('En Espera', 1, dia, datetime(2026, 12, 1, 15, 26), datetime(2026, 12, 1, 15, 39), datetime(2026, 12, 1, 16, 33)),
        _fila('Resuelto', 2, dia, datetime(2026, 12, 1, 9, 0), datetime(2026, 12, 1, 9, 10), datetime(2026, 12, 1, 10, 0)),
    ))
    esp, res = rows
    assert esp[idx['Fecha de Cierre']] is None                         # sin cierre mientras siga En Espera
    assert esp[idx['Respuesta final minutos']] == 54                   # pero la respuesta final se mide hasta el último toque
    assert res[idx['Fecha de Cierre']] == datetime(2026, 12, 1)
    assert res[idx['Respuesta final minutos']] == 50


def test_ticket_sin_fecha_inicio_cuenta_el_dia_de_su_asignacion():
    dia = datetime(2026, 12, 1, 8, 30)
    h, idx, rows = p.normaliza_tickets(*_filas(_fila('En Espera', 3, dia, None, None, None)))
    assert rows[0][idx['Fecha de Recepción']] == datetime(2026, 12, 1)


def test_mes_cerrado_no_cuenta_como_pendiente_lo_que_ya_se_cerro():
    from datetime import date
    idx = {'Fecha de Recepción': 0, 'Fecha de Cierre': 1, 'Estatus del Ticket': 2}
    cerrado_despues = (datetime(2026, 10, 30), datetime(2026, 11, 23), 'Resuelto')
    sigue_abierto = (datetime(2026, 10, 30), None, 'En Espera')
    corte = date(2026, 10, 31)
    assert p.es_abierto_al_corte(cerrado_despues, idx, corte) is True                          # foto del día (vistas diarias)
    assert p.es_abierto_al_corte(cerrado_despues, idx, corte, estado_actual=True) is False     # mes ya cerrado: ya no es pendiente
    assert p.es_abierto_al_corte(sigue_abierto, idx, corte, estado_actual=True) is True
